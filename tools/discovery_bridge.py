#!/usr/bin/env python3
"""Optional stdlib LAN discovery bridge. Run on the camera-side host, not HA."""

from __future__ import annotations

import argparse
import asyncio
import hmac
from http.server import BaseHTTPRequestHandler, HTTPServer
import importlib.util
import ipaddress
import json
from pathlib import Path
import time

_DISCOVERY_FILE = Path(__file__).resolve().parents[1] / "custom_components/iptime_cam/discovery.py"
_SPEC = importlib.util.spec_from_file_location("iptime_lan_discovery", _DISCOVERY_FILE)
if _SPEC is None or _SPEC.loader is None:
    raise RuntimeError("The discovery module is missing")
_DISCOVERY = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_DISCOVERY)


def private_listener(value: str) -> str:
    """Only an explicit loopback, RFC1918, or shared-address-space IPv4 listener is allowed."""
    try:
        address = ipaddress.IPv4Address(value)
    except ipaddress.AddressValueError:
        raise argparse.ArgumentTypeError("Listen address must be an IPv4 address") from None
    networks = ("127.0.0.0/8", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "100.64.0.0/10")
    if not any(address in ipaddress.IPv4Network(network) for network in networks):
        raise argparse.ArgumentTypeError("Listen on an explicit private or shared-address-space address")
    return str(address)


def read_token(path: Path) -> str:
    """Use a generated token file; never print its value or include it in errors."""
    if path.stat().st_size > 1024:
        raise ValueError("Token file is too large")
    token = path.read_text(encoding="ascii").strip()
    if len(token) < 32 or len(token) > 256 or any(not 33 <= ord(c) <= 126 for c in token):
        raise ValueError("Token must contain 32 to 256 ASCII characters without whitespace")
    return token


def handler_for(token: str, interface: str, timeout: float):
    """Create a handler with a short cache; no API controls camera settings."""
    cached: list[dict] | None = None
    cached_at = 0.0

    class Handler(BaseHTTPRequestHandler):
        server_version = "iptime-discovery/1"
        sys_version = ""

        def setup(self):
            super().setup()
            self.connection.settimeout(5)

        def log_message(self, format, *args):
            # Default HTTP logs may include request data. No request logging.
            pass

        def respond(self, status: int, body: dict) -> None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(data)
            self.close_connection = True

        def do_GET(self):
            nonlocal cached, cached_at
            supplied = self.headers.get("Authorization", "")
            expected = f"Bearer {token}"
            if not hmac.compare_digest(supplied.encode("utf-8"), expected.encode("ascii")):
                self.respond(401, {"error": "unauthorized"})
                return
            if self.path != "/discover":
                self.respond(404, {"error": "not_found"})
                return
            if cached is None or time.monotonic() - cached_at > 2:
                try:
                    cached = asyncio.run(_DISCOVERY.discover(timeout=timeout, interface=interface))
                except (OSError, ValueError):
                    self.respond(503, {"error": "discovery_unavailable"})
                    return
                cached_at = time.monotonic()
            self.respond(200, {"devices": cached})

    return Handler


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--listen", type=private_listener, required=True)
    parser.add_argument("--port", type=int, default=29702)
    parser.add_argument("--interface", required=True, help="IPv4 address of the camera-facing network interface")
    parser.add_argument("--token-file", type=Path, required=True)
    parser.add_argument("--timeout", type=float, default=5)
    options = parser.parse_args()
    if not 1 <= options.port <= 65535:
        parser.error("Port must be between 1 and 65535")
    if not 0 < options.timeout <= 30:
        parser.error("Discovery timeout must be between 0 and 30 seconds")
    try:
        ipaddress.IPv4Address(options.interface)
        token = read_token(options.token_file)
    except (ValueError, OSError):
        parser.error("Check the camera interface address and token file")
    server = HTTPServer((options.listen, options.port), handler_for(token, options.interface, options.timeout))
    print(f"Discovery bridge listening on {options.listen}:{options.port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
