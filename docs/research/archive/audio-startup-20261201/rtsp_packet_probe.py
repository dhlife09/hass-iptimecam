"""Bounded RTSP-over-TCP metadata probe. Discard media, retain counters only."""

import base64
import hashlib
import re
import secrets
import socket
import struct
import time
from urllib.parse import urlsplit, urlunsplit, urljoin


class PacketProbe:
    def __init__(self, source):
        parsed = urlsplit(source)
        from urllib.parse import unquote

        self.username = unquote(parsed.username or "")
        self.password = unquote(parsed.password or "")
        host = parsed.hostname
        authority = f"[{host}]" if ":" in host else host
        self.uri = urlunsplit(
            (parsed.scheme, f"{authority}:{parsed.port or 554}", parsed.path, parsed.query, "")
        )
        self.address = host, parsed.port or 554
        self.sock = None
        self.cseq = 0
        self.challenge = None
        self.nonce_count = 0
        self.session = None
        self.channels = {}
        self.packet_types = {}
        self.events = []
        self.started = time.monotonic()
        self.deadline = self.started + 15

    def read(self, size):
        result = bytearray()
        while len(result) < size:
            remaining = self.deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("RTSP probe time budget ended")
            self.sock.settimeout(min(self.sock.gettimeout() or 2, remaining))
            data = self.sock.recv(size - len(result))
            if not data:
                raise EOFError("RTSP peer closed")
            result.extend(data)
        return bytes(result)

    def packet(self):
        header = self.read(3)
        channel, size = header[0], struct.unpack("!H", header[1:])[0]
        data = self.read(size)
        if len(data) >= 12 and data[0] >> 6 == 2:
            key = f"{channel}:{data[1] & 127}"
            self.packet_types[key] = self.packet_types.get(key, 0) + 1
        if channel not in self.channels or len(data) < 12 or data[0] >> 6 != 2:
            return
        info = self.channels[channel]
        info["packets"] += 1
        info["bytes"] += size
        if info["first_packet_ms"] is None:
            info["first_packet_ms"] = round((time.monotonic() - self.started) * 1000)
            info["payload_type"] = data[1] & 127
            info["first_timestamp"] = struct.unpack("!I", data[4:8])[0]
        info["last_timestamp"] = struct.unpack("!I", data[4:8])[0]
        # data dies here; no media payload is returned or retained.

    def response(self):
        first = self.read(1)
        while first == b"$":
            self.packet()
            first = self.read(1)
        raw = bytearray(first)
        while not raw.endswith(b"\r\n\r\n"):
            if len(raw) > 32768:
                raise ValueError("Oversized RTSP response")
            raw.extend(self.read(1))
        lines = raw.decode("iso-8859-1").split("\r\n")
        status = int(lines[0].split()[1])
        headers = {}
        for line in lines[1:]:
            if ":" in line:
                key, value = line.split(":", 1)
                headers[key.lower()] = value.strip()
        length = int(headers.get("content-length", 0))
        if not 0 <= length <= 32768:
            raise ValueError("Oversized RTSP body")
        body = self.read(length)
        return status, headers, body

    def authorization(self, method, uri):
        if not self.challenge:
            return None
        scheme, _, detail = self.challenge.partition(" ")
        if scheme.lower() == "basic":
            return "Basic " + base64.b64encode(f"{self.username}:{self.password}".encode()).decode()
        if scheme.lower() != "digest":
            raise ValueError("Unsupported RTSP authentication")
        fields = {
            m[0].lower(): m[1] or m[2]
            for m in re.findall(r'(\w+)\s*=\s*(?:"([^"]*)"|([^,\s]+))', detail)
        }
        if fields.get("algorithm", "MD5").upper() != "MD5":
            raise ValueError("Unsupported digest algorithm")

        def md5(value):
            return hashlib.md5(value.encode()).hexdigest()

        a1 = md5(f"{self.username}:{fields['realm']}:{self.password}")
        a2 = md5(f"{method}:{uri}")
        qop = fields.get("qop")
        extras = ""
        if qop:
            if "auth" not in [part.strip() for part in qop.split(",")]:
                raise ValueError("Unsupported digest qop")
            self.nonce_count += 1
            nc = f"{self.nonce_count:08x}"
            cnonce = secrets.token_hex(8)
            response = md5(f"{a1}:{fields['nonce']}:{nc}:{cnonce}:auth:{a2}")
            extras = f', qop=auth, nc={nc}, cnonce="{cnonce}"'
        else:
            response = md5(f"{a1}:{fields['nonce']}:{a2}")
        if "opaque" in fields:
            extras += f', opaque="{fields["opaque"]}"'
        return (
            f'Digest username="{self.username}", realm="{fields["realm"]}", nonce="{fields["nonce"]}", uri="{uri}", response="{response}"'
            + extras
        )

    def request(self, method, uri=None, extra=None, retry=True):
        uri = uri or self.uri
        self.cseq += 1
        lines = [
            f"{method} {uri} RTSP/1.0",
            f"CSeq: {self.cseq}",
            "User-Agent: iptime-local-metadata-probe",
        ]
        if auth := self.authorization(method, uri):
            lines.append("Authorization: " + auth)
        if self.session:
            lines.append("Session: " + self.session)
        lines += [f"{key}: {value}" for key, value in (extra or {}).items()]
        self.sock.sendall(("\r\n".join(lines) + "\r\n\r\n").encode())
        status, headers, body = self.response()
        self.events.append(
            {
                "method": method,
                "status": status,
                "elapsed_ms": round((time.monotonic() - self.started) * 1000),
            }
        )
        if status == 401 and retry and "www-authenticate" in headers:
            self.challenge = headers["www-authenticate"]
            return self.request(method, uri, extra, retry=False)
        if status != 200:
            raise ValueError(f"{method} status {status}")
        if "session" in headers:
            self.session = headers["session"].split(";")[0]
        return headers, body

    def run(self, seconds=5, deadline=None):
        self.started = time.monotonic()
        self.deadline = min(deadline or float("inf"), self.started + 13)
        self.sock = socket.create_connection(self.address, timeout=2)
        self.sock.settimeout(2)
        report = {
            "media_saved": False,
            "events": self.events,
            "tracks": [],
            "channel_payload_counts": self.packet_types,
        }
        try:
            self.request("OPTIONS")
            headers, sdp = self.request("DESCRIBE", extra={"Accept": "application/sdp"})
            base = headers.get("content-base", self.uri + "/")
            tracks = []
            track = None
            for line in sdp.decode().splitlines():
                if line.startswith("m="):
                    track = {"media": line[2:].split()[0]}
                    tracks.append(track)
                elif track is not None and line.startswith("a=control:"):
                    track["control"] = line.partition(":")[2]
                elif track is not None and line.startswith("a=rtpmap:"):
                    track["codec"] = line.split(" ", 1)[-1]
            for index, track in enumerate(tracks):
                if track["media"] not in ("video", "audio") or "control" not in track:
                    continue
                uri = urljoin(base, track["control"])
                headers, _ = self.request(
                    "SETUP",
                    uri,
                    {"Transport": f"RTP/AVP/TCP;unicast;interleaved={index * 2}-{index * 2 + 1}"},
                )
                match = re.search(r"interleaved=(\d+)-(\d+)", headers.get("transport", ""), re.I)
                if not match:
                    raise ValueError("Missing interleaved transport")
                info = {
                    "media": track["media"],
                    "codec": track.get("codec"),
                    "channel": int(match[1]),
                    "packets": 0,
                    "bytes": 0,
                    "first_packet_ms": None,
                }
                self.channels[int(match[1])] = info
                report["tracks"].append(info)
            self.request("PLAY")
            listen_end = min(time.monotonic() + seconds, self.deadline)
            while time.monotonic() < listen_end:
                self.sock.settimeout(min(0.5, listen_end - time.monotonic()))
                try:
                    first = self.read(1)
                    if first != b"$":
                        raise ValueError("Unexpected streaming frame")
                    self.sock.settimeout(2)
                    self.packet()
                except socket.timeout:
                    continue
        except (OSError, EOFError, ValueError) as error:
            report["error"] = type(error).__name__ + ": " + str(error)
        finally:
            if self.session:
                try:
                    self.sock.settimeout(1)
                    self.request("TEARDOWN")
                except (OSError, EOFError, ValueError):
                    pass
            self.sock.close()
        return report
