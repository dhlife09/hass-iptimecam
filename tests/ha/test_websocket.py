"""Real HA WebSocket auth/schema tests with camera and discovery I/O mocked."""
import base64
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

pytest.importorskip("homeassistant")

from custom_components.iptime_cam.const import DOMAIN, MAX_VOICE_BYTES
from custom_components.iptime_cam.discovery import DiscoveryBridgeError
from custom_components.iptime_cam.websocket import async_register


@pytest.fixture
def camera(hass):
    """One loaded entry; no network camera is contacted by these tests."""
    coordinator = SimpleNamespace(
        entry=SimpleNamespace(title="Fixture camera"),
        camera_entity="camera.fixture_camera",
        has_ptz=True,
        client=SimpleNamespace(ptz=AsyncMock(), send_voice=AsyncMock()),
    )
    hass.data[DOMAIN] = {"camera-entry": coordinator}
    async_register(hass)
    return coordinator


@pytest.fixture
async def ws(hass, hass_ws_client, camera):
    return await hass_ws_client(hass)


async def request(ws, message):
    await ws.send_json_auto_id(message)
    return await ws.receive_json()


async def test_list_exposes_only_card_metadata(ws):
    result = await request(ws, {"type": "iptime_cam/list"})
    assert result["success"]
    assert result["result"] == {"entries": [{
        "entry_id": "camera-entry", "title": "Fixture camera",
        "camera_entity": "camera.fixture_camera", "ptz": True,
    }]}


@pytest.mark.parametrize("message", [
    {"type": "iptime_cam/list"},
    {"type": "iptime_cam/ptz", "entry_id": "camera-entry", "direction": "left"},
    {"type": "iptime_cam/voice", "entry_id": "camera-entry", "audio": "AAA="},
    {"type": "iptime_cam/qr", "ssid": "FixtureWiFi", "wifi_password": "wifi-password",
     "username": "owner", "password": "camera-password"},
    {"type": "iptime_cam/discover"},
])
async def test_every_card_command_requires_admin(ws, hass_admin_user, camera, message):
    hass_admin_user.is_owner = False
    hass_admin_user.groups = []
    assert not hass_admin_user.is_admin
    with patch("custom_components.iptime_cam.websocket.build_payload") as build, \
         patch("custom_components.iptime_cam.websocket.discover", new_callable=AsyncMock) as scan:
        result = await request(ws, message)
    assert not result["success"]
    assert result["error"]["code"] == "unauthorized"
    camera.client.ptz.assert_not_awaited()
    camera.client.send_voice.assert_not_awaited()
    build.assert_not_called()
    scan.assert_not_awaited()


async def test_ptz_targets_selected_entry_and_rejects_missing_support(ws, camera):
    result = await request(ws, {"type": "iptime_cam/ptz", "entry_id": "camera-entry", "direction": "right"})
    assert result["success"]
    camera.client.ptz.assert_awaited_once_with("right")
    camera.client.ptz.reset_mock()
    camera.has_ptz = False
    result = await request(ws, {"type": "iptime_cam/ptz", "entry_id": "camera-entry", "direction": "right"})
    assert result["error"]["code"] == "camera_error"
    camera.client.ptz.assert_not_awaited()


async def test_voice_transports_exact_pcm_bytes_including_maximum_size(ws, camera):
    pcm = b"\x00\x80\xff\x7f" * (MAX_VOICE_BYTES // 4)
    result = await request(ws, {"type": "iptime_cam/voice", "entry_id": "camera-entry",
                                "audio": base64.b64encode(pcm).decode("ascii")})
    assert result["success"]
    camera.client.send_voice.assert_awaited_once_with(pcm)


@pytest.mark.parametrize("audio,code", [
    ("!!!!", "voice_failed"),
    ("AA==", "voice_failed"),  # Odd byte count cannot be PCM16.
    ("", "invalid_format"),
    ("A" * 213340, "invalid_format"),
    (base64.b64encode(b"\0" * (160000 + 2)).decode("ascii"), "voice_failed"),
])
async def test_invalid_voice_never_reaches_camera(ws, camera, audio, code):
    result = await request(ws, {"type": "iptime_cam/voice", "entry_id": "camera-entry", "audio": audio})
    assert not result["success"]
    assert result["error"]["code"] == code
    camera.client.send_voice.assert_not_awaited()


async def test_unloaded_voice_target_returns_bounded_error(ws, camera):
    result = await request(ws, {"type": "iptime_cam/voice", "entry_id": "missing", "audio": "AAA="})
    assert result["error"]["code"] == "voice_failed"
    camera.client.send_voice.assert_not_awaited()


async def test_qr_generates_svg_and_matching_key_without_persisting_credentials(ws, hass):
    result = await request(ws, {"type": "iptime_cam/qr", "ssid": "FixtureWiFi",
                                "wifi_password": "wifi-password", "username": "owner", "password": "camera-password"})
    assert result["success"]
    assert "<svg" in result["result"]["svg"]
    key = result["result"]["key"]
    assert len(key) == 4 and key.isascii() and key.isdigit() and int(key) > 0
    assert set(hass.data[DOMAIN]) == {"camera-entry"}
    assert "camera-password" not in result["result"]["svg"]


async def test_qr_validation_does_not_echo_credentials(ws):
    secret = "bad\npassword"
    result = await request(ws, {"type": "iptime_cam/qr", "ssid": "FixtureWiFi",
                                "wifi_password": secret, "username": "owner", "password": "camera-password"})
    assert result["error"]["code"] == "invalid_qr"
    assert secret not in str(result)
    assert "camera-password" not in str(result)


async def test_bridge_discovery_dispatch_and_error(ws):
    devices = [{"host": "192.0.2.20", "http_port": 80, "model": "ipTIME C200",
                "name": "Fixture", "serial": "fixture-serial", "default_admin": 0}]
    message = {"type": "iptime_cam/discover", "bridge_url": "http://100.64.0.10:18002", "bridge_token": "x" * 32}
    with patch("custom_components.iptime_cam.websocket.discover_via_bridge", new_callable=AsyncMock, return_value=devices) as bridge, \
         patch("custom_components.iptime_cam.websocket.discover", new_callable=AsyncMock) as local:
        result = await request(ws, message)
        assert result["success"]
        assert result["result"] == devices
        assert bridge.await_args.args[1:] == (message["bridge_url"], message["bridge_token"])
        local.assert_not_awaited()
        bridge.side_effect = DiscoveryBridgeError("Fixture unavailable")
        result = await request(ws, message)
        assert result["error"]["code"] == "discovery_failed"
        assert "x" * 32 not in str(result)
