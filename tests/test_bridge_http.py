"""Exercise the standalone Pi helper over real loopback HTTP on Linux."""
import http.client
import importlib.util
import json
from pathlib import Path
import sys
import threading

import pytest


@pytest.mark.skipif(sys.platform == "win32", reason="Pi helper targets Linux; Windows loopback reset under investigation")
def test_authentication_and_discovery_over_http(monkeypatch):
    spec = importlib.util.spec_from_file_location("bridge_http_test", Path(__file__).parents[1] / "tools/discovery_bridge.py")
    bridge = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(bridge)
    calls = []
    devices = [{"host": "192.0.2.21", "http_port": 80, "model": "ipTIME C200E", "name": "fixture", "serial": "1234", "default_admin": 0}]

    async def discover(**kwargs):
        calls.append(kwargs)
        return devices

    monkeypatch.setattr(bridge._DISCOVERY, "discover", discover)
    server = bridge.HTTPServer(("127.0.0.1", 0), bridge.handler_for("x" * 32, "192.0.2.3", 5))
    thread = threading.Thread(target=lambda: server.serve_forever(poll_interval=0.05), daemon=True)
    thread.start()

    def get(token=None):
        conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
        try:
            conn.request("GET", "/discover", headers={"Authorization": f"Bearer {token}"} if token else {})
            response = conn.getresponse()
            return response.status, json.loads(response.read())
        finally:
            conn.close()

    try:
        assert get()[0] == 401
        assert not calls
        assert get("x" * 32) == (200, {"devices": devices})
        assert get("x" * 32) == (200, {"devices": devices})
        assert len(calls) == 1
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
