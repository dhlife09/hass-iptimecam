"""Synthetic AAC/H264 RTSP fixture: no camera access or microphone data."""

import ast
import json
from pathlib import Path
import queue
import re
import socket
import struct
import subprocess
import threading
import time

HERE = Path(__file__).resolve().parent
repo = HERE.parents[3]
tree = ast.parse((repo / "custom_components/iptime_cam/audio.py").read_text(encoding="utf-8"))
fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "ffmpeg_arguments")
scope = {}
exec(compile(ast.Module(body=[fn], type_ignores=[]), "audio.py", "exec"), scope)
adts = subprocess.check_output(
    [
        "ffmpeg",
        "-v",
        "error",
        "-f",
        "lavfi",
        "-i",
        "sine=frequency=440:sample_rate=8000",
        "-t",
        "2",
        "-ac",
        "1",
        "-c:a",
        "aac",
        "-b:a",
        "16000",
        "-f",
        "adts",
        "pipe:1",
    ]
)
frames = []
offset = 0
while offset + 7 <= len(adts):
    assert adts[offset] == 255 and adts[offset + 1] & 240 == 240
    size = ((adts[offset + 3] & 3) << 11) | (adts[offset + 4] << 3) | (adts[offset + 5] >> 5)
    frames.append(adts[offset + 7 : offset + size])
    offset += size


def measure(name, extra):
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)
    listener.settimeout(5)
    url = f"rtsp://127.0.0.1:{listener.getsockname()[1]}/fixture"
    stopped = threading.Event()
    methods = []
    errors = []

    def serve():
        try:
            with listener.accept()[0] as peer:
                peer.settimeout(5)
                stream = peer.makefile("rb")
                audio_channel = None
                while not stopped.is_set():
                    line = stream.readline().decode().strip()
                    if not line:
                        break
                    method, path, _ = line.split()
                    methods.append(method + " " + path.rsplit("/", 1)[-1])
                    headers = {}
                    while (line := stream.readline()) not in (b"\r\n", b""):
                        key, value = line.decode().split(":", 1)
                        headers[key.lower()] = value.strip()
                    body = b""
                    fields = "Session: fixture123\r\n"
                    if method == "OPTIONS":
                        fields += "Public: OPTIONS, DESCRIBE, SETUP, PLAY, TEARDOWN\r\n"
                    if method == "DESCRIBE":
                        body = (
                            b"v=0\r\no=- 1 1 IN IP4 127.0.0.1\r\ns=Fixture\r\nc=IN IP4 127.0.0.1\r\nt=0 0\r\na=control:*\r\n"
                            b"m=video 0 RTP/AVP 96\r\na=rtpmap:96 H264/90000\r\na=fmtp:96 packetization-mode=1\r\na=control:trackID=0\r\n"
                            b"m=audio 0 RTP/AVP 97\r\na=rtpmap:97 MPEG4-GENERIC/8000/1\r\n"
                            b"a=fmtp:97 streamtype=5;profile-level-id=1;mode=AAC-hbr;config=1588;sizelength=13;indexlength=3;indexdeltalength=3\r\na=control:trackID=1\r\n"
                        )
                        fields += f"Content-Type: application/sdp\r\nContent-Base: {url}/\r\n"
                    if method == "SETUP":
                        fields += f"Transport: {headers['transport']}\r\n"
                        if path.endswith("trackID=1"):
                            audio_channel = int(
                                re.search(r"interleaved=(\d+)", headers["transport"])[1]
                            )
                    peer.sendall(
                        (
                            f"RTSP/1.0 200 OK\r\nCSeq: {headers['cseq']}\r\n{fields}Content-Length: {len(body)}\r\n\r\n"
                        ).encode()
                        + body
                    )
                    if method == "PLAY":
                        for i in range(150):
                            if stopped.is_set():
                                break
                            frame = frames[i % len(frames)]
                            packet = (
                                struct.pack("!BBHII", 128, 128 | 97, i, i * 1024, 12345)
                                + struct.pack("!HH", 16, len(frame) << 3)
                                + frame
                            )
                            peer.sendall(
                                b"$"
                                + bytes([audio_channel])
                                + struct.pack("!H", len(packet))
                                + packet
                            )
                            if stopped.wait(1024 / 8000):
                                break
                        break
        except (OSError, ValueError, TypeError) as error:
            errors.append(type(error).__name__)
        finally:
            listener.close()

    worker = threading.Thread(target=serve, daemon=True)
    worker.start()
    args = scope["ffmpeg_arguments"]("ffmpeg", url)
    args[args.index("-i") : args.index("-i")] = extra
    started = time.monotonic()
    proc = subprocess.Popen(
        args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL
    )
    chunks = queue.Queue()
    reader = threading.Thread(target=lambda: chunks.put(proc.stdout.read(4096)), daemon=True)
    reader.start()
    try:
        chunk = chunks.get(timeout=12)
        result = {
            "name": name,
            "first_4096_ms": round((time.monotonic() - started) * 1000),
            "bytes": len(chunk),
        }
    except queue.Empty:
        result = {"name": name, "no_output_within_seconds": 12}
    finally:
        stopped.set()
        if proc.poll() is None:
            proc.terminate()
        proc.wait(timeout=3)
        reader.join(timeout=2)
        worker.join(timeout=2)
    return {
        **result,
        "methods": methods,
        "fixture_errors": errors,
        "stderr": proc.stderr.read().decode(errors="replace")[-1500:],
    }


results = []
for name, extra in [
    ("current", []),
    ("audio_only", ["-allowed_media_types", "audio"]),
    (
        "audio_only_short_probe",
        ["-allowed_media_types", "audio", "-analyzeduration", "1000000", "-probesize", "32768"],
    ),
]:
    result = measure(name, extra)
    results.append(result)
    print(json.dumps(result), flush=True)
(HERE / "aac-result.local.json").write_text(json.dumps(results, indent=2), encoding="utf-8")
