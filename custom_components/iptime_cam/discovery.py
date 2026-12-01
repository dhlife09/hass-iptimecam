"""Bounded local WS-Discovery for ipTIME cameras; no external service calls."""

from __future__ import annotations

import asyncio
import ipaddress
import json
import math
import re
import socket
from urllib.parse import unquote, urlsplit, urlunsplit
import uuid
import xml.etree.ElementTree as ET

MULTICAST_HOST = "239.255.255.250"
MULTICAST_PORT = 3702
MAX_PACKET_BYTES = 16_384
MAX_XML_ELEMENTS = 256
MAX_XML_DEPTH = 16
_SCOPE_PREFIX = "onvif://www.onvif.org/"
_PRIVATE_NETWORKS = tuple(ipaddress.IPv4Network(value) for value in
                          ("127.0.0.0/8", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "100.64.0.0/10"))
MAX_BRIDGE_BYTES = 65_536


class DiscoveryBridgeError(Exception):
    """Bridge connection or validated response failure (no credential details)."""


def _iptime_model(model: str) -> bool:
    return re.match(r"^iptime(?:[ _-]|$)", model, flags=re.IGNORECASE) is not None


def bridge_endpoint(url: str) -> str:
    """Validate an explicit private IPv4 bridge URL and return its endpoint."""
    try:
        parsed = urlsplit(url)
        if (parsed.scheme not in {"http", "https"} or parsed.username is not None
                or parsed.password is not None or parsed.query or parsed.fragment
                or parsed.path not in {"", "/", "/discover"}):
            raise ValueError
        host = ipaddress.IPv4Address(parsed.hostname)
        if not any(host in network for network in _PRIVATE_NETWORKS):
            raise ValueError
        if parsed.port is not None and not 1 <= parsed.port <= 65535:
            raise ValueError
    except (ValueError, TypeError, AttributeError):
        raise ValueError("Bridge URL must use an explicit private or shared-address-space IPv4 address") from None
    return urlunsplit((parsed.scheme, parsed.netloc, "/discover", "", ""))


async def discover_via_bridge(session, url: str, token: str) -> list[dict]:
    """Use an aiohttp ClientSession to query the optional camera-LAN bridge.

    Redirects are rejected and HTTPS certificate validation stays enabled.
    Only private or shared-address-space IP literals are accepted; no DNS resolution is needed.
    """
    endpoint = bridge_endpoint(url)
    if (not isinstance(token, str) or not 32 <= len(token) <= 256
            or any(not 33 <= ord(char) <= 126 for char in token)):
        raise ValueError("Bridge token must be 32 to 256 non-whitespace ASCII characters")
    try:
        async with session.get(endpoint, headers={"Authorization": f"Bearer {token}"},
                               allow_redirects=False, timeout=35) as response:
            if response.status != 200:
                raise DiscoveryBridgeError("Discovery bridge rejected the request")
            data = bytearray()
            async for chunk in response.content.iter_chunked(8192):
                data.extend(chunk)
                if len(data) > MAX_BRIDGE_BYTES:
                    raise DiscoveryBridgeError("Discovery bridge response is too large")
            body = json.loads(data)
        if not isinstance(body, dict) or not isinstance(body.get("devices"), list) or len(body["devices"]) > 128:
            raise ValueError
        found = {}
        for row in body["devices"]:
            if not isinstance(row, dict):
                raise ValueError
            host = _unicast_ipv4(row.get("host"))
            port = row.get("http_port")
            if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
                raise ValueError
            if any(not isinstance(row.get(key), str) or len(row[key]) > 256
                   for key in ("model", "name", "serial")):
                raise ValueError
            if not _iptime_model(row["model"]):
                raise ValueError
            default_admin = row.get("default_admin")
            if default_admin is not None and (type(default_admin) is not int or default_admin not in {0, 1}):
                raise ValueError
            found[(host, port)] = {"host": host, "http_port": port, "model": row["model"],
                                   "name": row["name"], "serial": row["serial"], "default_admin": default_admin}
        return list(found.values())
    except DiscoveryBridgeError:
        raise
    except Exception:
        raise DiscoveryBridgeError("Discovery bridge is unavailable or returned invalid data") from None


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _unicast_ipv4(value: str) -> str:
    address = ipaddress.IPv4Address(value)
    if address.is_multicast or address.is_unspecified or address.is_loopback or address.is_reserved:
        raise ValueError("Discovery requires a unicast camera IPv4 address")
    if str(address) == "255.255.255.255":
        raise ValueError("Broadcast addresses are not camera addresses")
    return str(address)


def _bounded_xml(packet: bytes) -> ET.Element | None:
    if not isinstance(packet, bytes) or not packet or len(packet) > MAX_PACKET_BYTES:
        return None
    try:
        # UTF-8 only prevents alternate-encoding DTD/entity declarations bypassing
        # the check below. Camera discovery observed in the app uses UTF-8.
        text = packet.decode("utf-8-sig", errors="strict")
        if "\x00" in text or "<!DOCTYPE" in text.upper() or "<!ENTITY" in text.upper():
            return None
        root = ET.fromstring(text)
    except (UnicodeDecodeError, ET.ParseError, ValueError):
        return None
    pending = [(root, 1)]
    count = 0
    while pending:
        element, depth = pending.pop()
        count += 1
        if count > MAX_XML_ELEMENTS or depth > MAX_XML_DEPTH:
            return None
        pending.extend((child, depth + 1) for child in element)
    return root


def parse_response(packet: bytes, host: str) -> list[dict]:
    """Parse ipTIME ProbeMatches; host is UDP source, never an advertised URL.

    Supports legacy EfmInfo elements and newer ONVIF scope attributes from the
    app parser. It does not claim that all ONVIF capabilities are implemented.
    Unknown default-admin status is None; missing serial remains an empty string.
    """
    try:
        host = _unicast_ipv4(host)
    except (ValueError, TypeError):
        return []
    root = _bounded_xml(packet)
    if root is None or _local(root.tag) != "Envelope":
        return []
    devices = []
    for match in root.iter():
        if _local(match.tag) != "ProbeMatch":
            continue
        values: dict[str, str] = {}
        for element in match.iter():
            name = _local(element.tag)
            if name in {"Types", "Scopes", "HttpPort", "Serial", "DefaultAdmin", "CamName"}:
                values.setdefault(name, (element.text or "").strip())
        if not any(value.rsplit(":", 1)[-1] == "NetworkVideoTransmitter"
                   for value in values.get("Types", "").split()):
            continue
        scopes: dict[str, str] = {}
        for scope in values.get("Scopes", "").split():
            if scope.startswith(_SCOPE_PREFIX):
                parts = scope[len(_SCOPE_PREFIX):].split("/", 1)
                if len(parts) == 2:
                    scopes.setdefault(parts[0], unquote(parts[1], errors="replace"))
        model = next((scopes[key] for key in ("hardware", "model", "name")
                      if scopes.get(key)), "")
        if not _iptime_model(model):
            continue
        try:
            port = int(values.get("HttpPort", scopes.get("HttpPort", "80")))
            if not 1 <= port <= 65535:
                continue
        except ValueError:
            continue
        raw_default = values.get("DefaultAdmin", scopes.get("DefaultAdmin", ""))
        default_admin = int(raw_default) if raw_default in {"0", "1"} else None
        devices.append({"host": host, "http_port": port, "model": model,
                        "name": values.get("CamName", scopes.get("CamName", "")),
                        "serial": values.get("Serial", scopes.get("Serial", "")),
                        "default_admin": default_admin})
    return devices


def build_probe() -> bytes:
    """Build the WS-Discovery 2005/04 Probe used by the Android app."""
    return (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope" '
        'xmlns:a="http://schemas.xmlsoap.org/ws/2004/08/addressing" '
        'xmlns:d="http://schemas.xmlsoap.org/ws/2005/04/discovery" '
        'xmlns:dn="http://www.onvif.org/ver10/network/wsdl">'
        f'<s:Header><a:MessageID>uuid:{uuid.uuid4()}</a:MessageID>'
        '<a:To>urn:schemas-xmlsoap-org:ws:2005:04:discovery</a:To>'
        '<a:Action>http://schemas.xmlsoap.org/ws/2005/04/discovery/Probe</a:Action>'
        '</s:Header><s:Body><d:Probe><d:Types>dn:NetworkVideoTransmitter</d:Types>'
        '<d:Scopes/></d:Probe></s:Body></s:Envelope>'
    ).encode("utf-8")


async def discover(timeout: float = 5, interface: str = "0.0.0.0") -> list[dict]:
    """Discover cameras on one local IPv4 interface, bounded to at most 30s.

    TCP proxies do not relay this multicast. Run on the camera LAN or use the
    optional authenticated discovery bridge. Errors propagate to the caller.
    """
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not math.isfinite(timeout) or not 0 < timeout <= 30:
        raise ValueError("Discovery timeout must be between 0 and 30 seconds")
    address = ipaddress.IPv4Address(interface)
    if interface != "0.0.0.0" and (address.is_multicast or address.is_loopback or address.is_reserved):
        raise ValueError("Interface must be a local LAN IPv4 address or 0.0.0.0")
    loop = asyncio.get_running_loop()
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    found: dict[tuple[str, int], dict] = {}
    try:
        sock.setblocking(False)
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 1)
        if interface != "0.0.0.0":
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(interface))
        sock.bind((interface, 0))
        deadline = loop.time() + timeout
        next_probe = 0.0
        while loop.time() < deadline:
            now = loop.time()
            if now >= next_probe:
                await loop.sock_sendto(sock, build_probe(), (MULTICAST_HOST, MULTICAST_PORT))
                next_probe = now + 0.5
            remaining = min(deadline, next_probe) - loop.time()
            if remaining <= 0:
                continue
            try:
                packet, peer = await asyncio.wait_for(
                    loop.sock_recvfrom(sock, MAX_PACKET_BYTES + 1), remaining)
            except asyncio.TimeoutError:
                continue
            for device in parse_response(packet, peer[0]):
                found[(device["host"], device["http_port"])] = device
                if len(found) >= 128:
                    return sorted(found.values(), key=lambda item: (item["host"], item["http_port"]))
        return sorted(found.values(), key=lambda item: (item["host"], item["http_port"]))
    finally:
        sock.close()
