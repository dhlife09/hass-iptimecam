"""Measure first output from real FFmpeg against a synthetic PCMU RTSP source."""

import ast
import audioop
import json
from pathlib import Path
import queue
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


def measure(name, extra):
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)
    listener.settimeout(5)
    url = f"rtsp://127.0.0.1:{listener.getsockname()[1]}/fixture"
    stopped = threading.Event()
    methods = []

    def serve():
        try:
            with listener.accept()[0] as peer:
                peer.settimeout(5)
                stream = peer.makefile("rb")
                while not stopped.is_set():
                    line = stream.readline().decode().strip()
                    if not line:
                        break
                    method = line.split()[0]
                    methods.append(method)
                    headers = {}
                    while (line := stream.readline()) not in (b"\r\n", b""):
                        key, value = line.decode().split(":", 1)
                        headers[key.lower()] = value.strip()
                    body = b""
                    fields = "Session: fixture123\r\n"
                    if method == "OPTIONS":
                        fields += "Public: OPTIONS, DESCRIBE, SETUP, PLAY, TEARDOWN\r\n"
                    if method == "DESCRIBE":
                        body = b"v=0\r\no=- 1 1 IN IP4 127.0.0.1\r\ns=Fixture\r\nc=IN IP4 127.0.0.1\r\nt=0 0\r\na=control:*\r\nm=audio 0 RTP/AVP 0\r\na=rtpmap:0 PCMU/8000/1\r\na=control:trackID=0\r\n"
                        fields += f"Content-Type: application/sdp\r\nContent-Base: {url}/\r\n"
                    if method == "SETUP":
                        fields += f"Transport: {headers['transport']}\r\n"
                    peer.sendall(
                        (
                            f"RTSP/1.0 200 OK\r\nCSeq: {headers['cseq']}\r\n{fields}Content-Length: {len(body)}\r\n\r\n"
                        ).encode()
                        + body
                    )
                    if method == "PLAY":
                        samples = audioop.lin2ulaw(bytes(320), 2)
                        for i in range(1000):
                            if stopped.is_set():
                                break
                            packet = struct.pack("!BBHII", 0x80, 0, i, i * 160, 12345) + samples
                            peer.sendall(b"$\x00" + struct.pack("!H", len(packet)) + packet)
                            time.sleep(0.02)
                        break
        except (OSError, ValueError):
            pass
        finally:
            listener.close()

    worker = threading.Thread(target=serve, daemon=True)
    worker.start()
    args = scope["ffmpeg_arguments"]("ffmpeg", url)
    idx = args.index("-i")
    args[idx:idx] = extra
    started = time.monotonic()
    proc = subprocess.Popen(
        args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE
    )
    chunks = queue.Queue()
    reader = threading.Thread(target=lambda: chunks.put(proc.stdout.read(4096)), daemon=True)
    reader.start()
    try:
        chunk = chunks.get(timeout=15)
        result = {
            "name": name,
            "first_4096_bytes_ms": round((time.monotonic() - started) * 1000),
            "bytes": len(chunk),
            "methods": methods,
        }
    except queue.Empty:
        result = {"name": name, "no_output_within_seconds": 15, "methods": methods}
    finally:
        stopped.set()
        proc.terminate()
        proc.wait(timeout=5)
        worker.join(timeout=5)
        reader.join(timeout=5)
    return result


results = []
for name, extra in [
    ("current", []),
    ("audio_only", ["-allowed_media_types", "audio"]),
    (
        "audio_only_one_second_probe",
        ["-allowed_media_types", "audio", "-analyzeduration", "1000000", "-probesize", "32768"],
    ),
]:
    row = measure(name, extra)
    results.append(row)
    print(json.dumps(row), flush=True)
(HERE / "result.local.json").write_text(json.dumps(results, indent=2), encoding="utf-8")
