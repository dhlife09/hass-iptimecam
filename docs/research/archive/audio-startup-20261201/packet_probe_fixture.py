"""Exercise RTSP control, digest auth and packet counters using synthetic data."""

import hashlib
import re
import socket
import struct
import threading
import time
from rtsp_packet_probe import PacketProbe

listener = socket.socket()
listener.bind(("127.0.0.1", 0))
listener.listen(1)
url = f"rtsp://fixture:fixture-password@127.0.0.1:{listener.getsockname()[1]}/stream"
seen = []
failures = []


def server():
    try:
        with listener.accept()[0] as peer:
            peer.settimeout(3)
            stream = peer.makefile("rb")
            while True:
                first = stream.readline().decode()
                if not first:
                    break
                method, uri, _ = first.split()
                headers = {}
                while (line := stream.readline()) not in (b"", b"\r\n"):
                    k, v = line.decode().split(":", 1)
                    headers[k.lower()] = v.strip()
                seen.append(method)
                status = "200 OK"
                body = b""
                fields = "Session: test-session\r\n"
                if method == "DESCRIBE" and "authorization" not in headers:
                    status = "401 Unauthorized"
                    fields = (
                        'WWW-Authenticate: Digest realm="fixture", nonce="nonce", qop="auth"\r\n'
                    )
                else:
                    if method != "OPTIONS":
                        values = {
                            m[0]: m[1] or m[2]
                            for m in re.findall(
                                r'(\w+)=(?:"([^"]*)"|([^,\s]+))', headers["authorization"]
                            )
                        }

                        def md5(s):
                            return hashlib.md5(s.encode()).hexdigest()

                        expected = md5(
                            f"{md5('fixture:fixture:fixture-password')}:nonce:{values['nc']}:{values['cnonce']}:auth:{md5(method + ':' + uri)}"
                        )
                        assert values["response"] == expected
                    if method == "DESCRIBE":
                        base = uri + "/"
                        body = b"v=0\r\nm=video 0 RTP/AVP 96\r\na=rtpmap:96 H264/90000\r\na=control:Track_0\r\nm=audio 0 RTP/AVP 0\r\na=rtpmap:0 PCMU/8000/1\r\na=control:Track_1\r\n"
                        fields += f"Content-Base: {base}\r\n"
                    if method == "SETUP":
                        fields += "Transport: " + headers["transport"] + "\r\n"
                peer.sendall(
                    (
                        f"RTSP/1.0 {status}\r\nCSeq: {headers['cseq']}\r\n{fields}Content-Length: {len(body)}\r\n\r\n"
                    ).encode()
                    + body
                )
                if method == "PLAY":
                    for i in range(15):
                        for channel, pt in [(0, 96), (2, 0)]:
                            data = struct.pack("!BBHII", 128, pt, i, i * 160, 123) + bytes(160)
                            peer.sendall(
                                b"$" + bytes([channel]) + struct.pack("!H", len(data)) + data
                            )
                        time.sleep(0.01)
                if method == "TEARDOWN":
                    break
    except Exception as error:
        failures.append(repr(error))
    finally:
        listener.close()


worker = threading.Thread(target=server)
worker.start()
report = PacketProbe(url).run(seconds=0.2)
worker.join(timeout=4)
assert not failures, failures
assert "error" not in report, report
assert [track["media"] for track in report["tracks"]] == ["video", "audio"]
assert all(track["packets"] == 15 for track in report["tracks"]), report
assert seen == ["OPTIONS", "DESCRIBE", "DESCRIBE", "SETUP", "SETUP", "PLAY", "TEARDOWN"], seen
print("Synthetic digest, setup, packet counts and teardown passed; media payload discarded.")
