"""Synthetic loopback PCMU RTSP/TCP source -> production FFmpeg arguments -> MP3.

This tests media transport/conversion, not an actual camera or HA HTTP endpoint.
Requires Python 3.12 (audioop), FFmpeg, and ffprobe on this development machine.
"""

import ast
import audioop
import json
import math
from pathlib import Path
import socket
import struct
import subprocess
import threading
import time

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
module = ast.parse((ROOT / "custom_components/iptime_cam/audio.py").read_text(encoding="utf-8"))
function = next(
    node
    for node in module.body
    if isinstance(node, ast.FunctionDef) and node.name == "ffmpeg_arguments"
)
scope = {}
exec(
    compile(ast.Module(body=[function], type_ignores=[]), "audio.py:ffmpeg_arguments", "exec"),
    scope,
)
listener = socket.socket()
listener.bind(("127.0.0.1", 0))
listener.listen(1)
listener.settimeout(15)
port = listener.getsockname()[1]
url = f"rtsp://127.0.0.1:{port}/fixture"
methods = []
errors = []


def serve():
    try:
        with listener.accept()[0] as peer:
            peer.settimeout(15)
            stream = peer.makefile("rb")
            while True:
                first = stream.readline().decode().strip()
                if not first:
                    break
                method = first.split()[0]
                methods.append(method)
                headers = {}
                while (line := stream.readline()) not in (b"\r\n", b"\n", b""):
                    key, value = line.decode().split(":", 1)
                    headers[key.lower()] = value.strip()
                body = b""
                extra = "Session: fixture123\r\n"
                if method == "OPTIONS":
                    extra += "Public: OPTIONS, DESCRIBE, SETUP, PLAY, TEARDOWN\r\n"
                elif method == "DESCRIBE":
                    body = (
                        "v=0\r\no=- 1 1 IN IP4 127.0.0.1\r\ns=PCMU fixture\r\n"
                        "c=IN IP4 127.0.0.1\r\nt=0 0\r\na=control:*\r\n"
                        "m=audio 0 RTP/AVP 0\r\na=rtpmap:0 PCMU/8000/1\r\n"
                        "a=control:trackID=0\r\n"
                    ).encode()
                    extra += f"Content-Type: application/sdp\r\nContent-Base: {url}/\r\n"
                elif method == "SETUP":
                    transport = headers["transport"]
                    assert "RTP/AVP/TCP" in transport, transport
                    extra += f"Transport: {transport}\r\n"
                peer.sendall(
                    (
                        f"RTSP/1.0 200 OK\r\nCSeq: {headers['cseq']}\r\n{extra}Content-Length: {len(body)}\r\n\r\n"
                    ).encode()
                    + body
                )
                if method == "PLAY":
                    for sequence in range(150):
                        pcm = b"".join(
                            struct.pack(
                                "<h",
                                int(
                                    12000
                                    * math.sin(2 * math.pi * 440 * (sequence * 160 + n) / 8000)
                                ),
                            )
                            for n in range(160)
                        )
                        packet = struct.pack(
                            "!BBHII", 0x80, 0, sequence, sequence * 160, 12345
                        ) + audioop.lin2ulaw(pcm, 2)
                        peer.sendall(b"$\x00" + struct.pack("!H", len(packet)) + packet)
                        time.sleep(0.02)
                    break
    except Exception as error:
        errors.append(type(error).__name__)
    finally:
        listener.close()


worker = threading.Thread(target=serve, daemon=True)
worker.start()
result = subprocess.run(scope["ffmpeg_arguments"]("ffmpeg", url), capture_output=True, timeout=25)
worker.join(timeout=5)
assert not worker.is_alive() and not errors, errors
assert "SETUP" in methods and "PLAY" in methods, methods
assert result.returncode == 0 and len(result.stdout) > 1000, (
    result.returncode,
    result.stderr.decode(),
)
output = HERE / "synthetic-listening.mp3"
output.write_bytes(result.stdout)
probe = subprocess.run(
    [
        "ffprobe",
        "-v",
        "error",
        "-show_entries",
        "stream=codec_name,sample_rate,channels",
        "-of",
        "json",
        str(output),
    ],
    capture_output=True,
    text=True,
    check=True,
)
info = json.loads(probe.stdout)
assert info["streams"][0] == {"codec_name": "mp3", "sample_rate": "44100", "channels": 1}, info
report = {
    "source": "synthetic PCMU 8000 Hz mono RTSP over TCP on loopback",
    "methods": methods,
    "production_argument_function": True,
    "bytes": len(result.stdout),
    "output": info,
    "physical_camera": False,
    "home_assistant_http": False,
}
(HERE / "result.local.json").write_text(json.dumps(report, indent=2) + "\n")
print(json.dumps(report))
