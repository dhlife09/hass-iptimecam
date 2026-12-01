"""Synthetic responses from observed APK tags/scopes, not camera captures."""

import asyncio
import importlib.util
import json
from pathlib import Path

import pytest

_SPEC = importlib.util.spec_from_file_location("discovery_under_test", Path(__file__).parents[1] / "custom_components/iptime_cam/discovery.py")
discovery = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(discovery)


def response(scopes, extra="", xaddrs="http://192.0.2.20/onvif/device_service"):
    return f'''<?xml version="1.0"?><s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope"
      xmlns:d="http://schemas.xmlsoap.org/ws/2005/04/discovery" xmlns:a="urn:synthetic-efm">
      <s:Body><d:ProbeMatches><d:ProbeMatch>
      <d:Types>dn:NetworkVideoTransmitter</d:Types><d:Scopes>{scopes}</d:Scopes>
      <d:XAddrs>{xaddrs}</d:XAddrs>{extra}
      </d:ProbeMatch></d:ProbeMatches></s:Body></s:Envelope>'''.encode()


LEGACY = response("onvif://www.onvif.org/hardware/ipTIME%20C200", '''<a:EfmInfo>
    <a:HttpPort>80</a:HttpPort><a:Serial>0042</a:Serial><a:DefaultAdmin>0</a:DefaultAdmin>
    <a:CamName>front-door</a:CamName></a:EfmInfo>''')
MODERN = response("onvif://www.onvif.org/hardware/ipTIME%20C200E "
                  "onvif://www.onvif.org/HttpPort/8080 onvif://www.onvif.org/Serial/0043 "
                  "onvif://www.onvif.org/DefaultAdmin/1 onvif://www.onvif.org/CamName/side%20door")


def test_legacy_efm_fields():
    assert discovery.parse_response(LEGACY, "192.0.2.20") == [
        dict(host="192.0.2.20", http_port=80, model="ipTIME C200", name="front-door", serial="0042", default_admin=0)]


def test_modern_scope_fields():
    assert discovery.parse_response(MODERN, "192.0.2.21") == [
        dict(host="192.0.2.21", http_port=8080, model="ipTIME C200E", name="side door", serial="0043", default_admin=1)]


def test_discovery_does_not_follow_advertised_address():
    packet = response("onvif://www.onvif.org/hardware/ipTIME%20C200", xaddrs="http://example.invalid:9999/internal")
    device = discovery.parse_response(packet, "192.0.2.20")[0]
    assert device["host"] == "192.0.2.20"
    assert device["http_port"] == 80
    assert device["default_admin"] is None


@pytest.mark.parametrize("packet", [b"not xml", b"\x00", b"x" * (discovery.MAX_PACKET_BYTES + 1),
    b'<!DOCTYPE x [<!ENTITY p "expanded">]><Envelope>&p;</Envelope>',
    '<?xml version="1.0" encoding="utf-16"?><Envelope/>'.encode("utf-16"),
    response("onvif://www.onvif.org/hardware/OtherCamera"),
    response("onvif://www.onvif.org/hardware/ipTIME%20C200", "<a:HttpPort>65536</a:HttpPort>"),
    response("onvif://www.onvif.org/hardware/ipTIME%20C200", "<a:HttpPort>bad</a:HttpPort>")])
def test_malformed_non_iptime_or_oversized_packets_are_ignored(packet):
    assert discovery.parse_response(packet, "192.0.2.20") == []


@pytest.mark.parametrize("host", ["0.0.0.0", "127.0.0.1", "239.255.255.250", "255.255.255.255", "::1", "camera.local"])
def test_invalid_udp_sources_are_ignored(host):
    assert discovery.parse_response(LEGACY, host) == []


def test_excessive_xml_depth_is_ignored():
    extra = "<a:wrap>" * 20 + "</a:wrap>" * 20
    assert discovery.parse_response(response("onvif://www.onvif.org/hardware/ipTIME%20C200", extra), "192.0.2.20") == []


def test_probe_has_unique_message_id_and_expected_ws_discovery_type():
    first, second = discovery.build_probe(), discovery.build_probe()
    assert first != second
    assert b"dn:NetworkVideoTransmitter" in first
    assert b"ws/2005/04/discovery/Probe" in first


@pytest.mark.parametrize("timeout", [0, -1, 31, float("nan"), float("inf"), True])
def test_discovery_rejects_unbounded_timeouts_without_opening_socket(timeout):
    with pytest.raises(ValueError):
        asyncio.run(discovery.discover(timeout))


@pytest.mark.parametrize("interface", ["0.0.0.0", "10.0.0.10"])
def test_discovery_deduplicates_and_closes_socket(monkeypatch, interface):
    class Socket:
        closed = False
        def setblocking(self, value): pass
        def setsockopt(self, *args): pass
        def bind(self, address): assert address == (interface, 0)
        def close(self): self.closed = True
    sock = Socket()
    loop = asyncio.new_event_loop()
    monkeypatch.setattr(discovery.socket, "socket", lambda *args: sock)
    async def run():
        loop = asyncio.get_running_loop()
        sent = []
        calls = 0
        async def sendto(_sock, packet, peer): sent.append(peer)
        async def recvfrom(_sock, limit):
            nonlocal calls
            calls += 1
            if calls <= 2:
                return LEGACY, ("192.0.2.20", 3702)
            await asyncio.sleep(10)
        monkeypatch.setattr(loop, "sock_sendto", sendto)
        monkeypatch.setattr(loop, "sock_recvfrom", recvfrom)
        devices = await discovery.discover(0.02, interface)
        assert len(devices) == 1
        assert sent == [("239.255.255.250", 3702)]
    # Create the actual event loop before replacing socket.socket: its wakeup
    # socketpair must remain real on supported platforms.
    try:
        loop.run_until_complete(run())
    finally:
        loop.close()
    assert sock.closed


@pytest.mark.parametrize("url", ["http://0.0.0.0:29702", "http://8.8.8.8", "http://example.com", "http://camera.ts.net", "http://u:p@100.64.0.10", "http://100.64.0.10/?token=secret", "file:///etc/passwd", "http://100.64.0.10/path"])
def test_bridge_rejects_public_dynamic_or_credential_urls(url):
    with pytest.raises(ValueError):
        discovery.bridge_endpoint(url)


def test_bridge_endpoint_accepts_shared_address_space_base():
    assert discovery.bridge_endpoint("http://100.64.0.10:29702") == "http://100.64.0.10:29702/discover"


class FakeContent:
    def __init__(self, data): self.data = data
    async def iter_chunked(self, size):
        for start in range(0, len(self.data), size):
            yield self.data[start:start + size]


class FakeResponse:
    def __init__(self, data, status=200): self.content, self.status = FakeContent(data), status
    async def __aenter__(self): return self
    async def __aexit__(self, *args): pass


class FakeSession:
    def __init__(self, response): self.response = response
    def get(self, url, **kwargs):
        assert url == "http://100.64.0.10:29702/discover"
        assert kwargs["allow_redirects"] is False
        assert kwargs["headers"]["Authorization"] == "Bearer " + "x" * 32
        return self.response


def test_bridge_validates_response_and_deduplicates():
    row = discovery.parse_response(LEGACY, "192.0.2.20")[0]
    session = FakeSession(FakeResponse(json.dumps({"devices": [row, row]}).encode()))
    assert asyncio.run(discovery.discover_via_bridge(session, "http://100.64.0.10:29702", "x" * 32)) == [row]


@pytest.mark.parametrize("body,status", [(b"{}", 200), (b"{}", 302), (b"{}", 401), (b"{", 200), (b"x" * 65537, 200), (b'{"devices":[{"host":"127.0.0.1"}]}', 200)])
def test_bridge_malformed_redirect_or_oversized_response(body, status):
    session = FakeSession(FakeResponse(body, status))
    with pytest.raises(discovery.DiscoveryBridgeError):
        asyncio.run(discovery.discover_via_bridge(session, "http://100.64.0.10:29702", "x" * 32))


def test_stdlib_bridge_authentication_precedes_lan_scan(monkeypatch):
    """Exercise handler contract with mocked LAN scan and no network sockets."""
    spec = importlib.util.spec_from_file_location("bridge_under_test", Path(__file__).parents[1] / "tools/discovery_bridge.py")
    bridge = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(bridge)
    calls = []
    async def scan(**kwargs):
        calls.append(kwargs)
        return discovery.parse_response(LEGACY, "192.0.2.20")
    monkeypatch.setattr(bridge._DISCOVERY, "discover", scan)
    handler_class = bridge.handler_for("x" * 32, "10.0.0.10", 5)
    def request(headers=None):
        handler = object.__new__(handler_class)
        handler.headers = headers or {}
        handler.path = "/discover"
        responses = []
        handler.respond = lambda status, body: responses.append((status, body))
        handler.do_GET()
        return responses[0]
    assert request()[0] == 401
    assert calls == []
    status, body = request({"Authorization": "Bearer " + "x" * 32})
    assert status == 200
    assert body["devices"][0]["host"] == "192.0.2.20"
    assert calls == [{"timeout": 5, "interface": "10.0.0.10"}]
    assert request({"Authorization": "Bearer " + "x" * 32})[0] == 200
    assert len(calls) == 1
