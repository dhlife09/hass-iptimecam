"""HA config flow and entity lifecycle using mocked camera I/O, not hardware."""
from unittest.mock import AsyncMock, patch
from types import SimpleNamespace
import hashlib
import shlex
import pytest

pytest.importorskip("homeassistant")

from homeassistant import config_entries
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.setup import async_setup_component
try:
    from pytest_homeassistant.common import MockConfigEntry
except ModuleNotFoundError:
    from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.iptime_cam.const import DOMAIN

DATA = {"host": "192.0.2.20", "http_port": 80, "username": "owner", "password": "fixture-password", "rtsp_host": "192.0.2.20", "rtsp_port": 554, "stream": 0}
INFO = {"model": "C200", "name": "Test camera", "firmware": "1.094", "mac": "00:11:22:33:44:55"}


async def test_manual_flow(hass):
    with patch("custom_components.iptime_cam.config_flow.CameraClient") as factory, patch("custom_components.iptime_cam.async_setup_entry", return_value=True):
        factory.return_value.authenticate = AsyncMock()
        factory.return_value.info = AsyncMock(return_value=INFO)
        result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
        assert result["type"] == FlowResultType.MENU
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {"next_step_id": "manual"})
        assert result["type"] == FlowResultType.FORM
        result = await hass.config_entries.flow.async_configure(result["flow_id"], DATA)
        assert result["type"] == FlowResultType.CREATE_ENTRY
        assert result["result"].unique_id == INFO["mac"]


async def test_frontend_registers_a_versioned_loadable_card(hass, hass_client):
    from homeassistant.components.frontend import DATA_EXTRA_MODULE_URL
    from custom_components.iptime_cam.const import CARD_URL

    assert await async_setup_component(hass, DOMAIN, {})
    urls = [url for url in hass.data[DATA_EXTRA_MODULE_URL].urls if url.startswith("/iptime_cam/")]
    assert len(urls) == 2
    http = await hass_client()
    for name in ("iptime-camera-card", "iptime-camera-recovery"):
        url, = [url for url in urls if url.startswith(f"/iptime_cam/{name}.")]
        response = await http.get(url)
        assert response.status == 200
        assert "max-age=" in response.headers["Cache-Control"]
        script = await response.read()
        assert url == f"/iptime_cam/{name}.{hashlib.sha256(script).hexdigest()[:16]}.js"
        if name == "iptime-camera-card":
            assert b'customElements.define("iptime-camera-card"' in script
            manual = await http.get(f"{CARD_URL}?retry=1")
            assert manual.status == 200
            assert await manual.read() == script
            assert "max-age=" not in manual.headers.get("Cache-Control", "")
        else:
            assert b'./iptime-camera-card.js' in script
        # HA's service worker can show a page from before an update once more.
        previous = await http.get(f"/iptime_cam/{name}.{'0' * 16}.js")
        assert previous.status == 200
        assert await previous.read() == script
        assert previous.headers["Cache-Control"] == "no-cache"
    assert (await http.get(f"/iptime_cam/unknown.{'0' * 16}.js")).status == 404
    icon = await http.get("/iptime_cam/icon.png")
    assert icon.status == 200
    assert (await icon.read()).startswith(b"\x89PNG\r\n\x1a\n")


async def test_manual_form_http_serialization_and_host_validation(hass, hass_client):
    """Exercise the frontend's actual JSON boundary, not just Python flow calls."""
    assert await async_setup_component(hass, "config", {})
    assert await async_setup_component(hass, DOMAIN, {})
    http = await hass_client()
    with patch("custom_components.iptime_cam.config_flow.CameraClient") as factory, patch(
        "custom_components.iptime_cam.async_setup_entry", return_value=True
    ):
        factory.return_value.authenticate = AsyncMock()
        factory.return_value.info = AsyncMock(return_value=INFO)
        response = await http.post("/api/config/config_entries/flow", json={"handler": DOMAIN})
        assert response.status == 200
        menu = await response.json()
        endpoint = f"/api/config/config_entries/flow/{menu['flow_id']}"
        response = await http.post(endpoint, json={"next_step_id": "manual"})
        assert response.status == 200
        form = await response.json()
        assert form["type"] == "form"
        assert {field["name"] for field in form["data_schema"]} == set(DATA)
        response = await http.post(endpoint, json={**DATA, "host": "http://192.0.2.20:80/"})
        assert response.status == 200
        assert (await response.json())["errors"] == {"base": "invalid_host"}
        factory.assert_not_called()
        response = await http.post(endpoint, json=DATA)
        assert response.status == 200
        assert (await response.json())["type"] == "create_entry"
        factory.return_value.authenticate.assert_awaited_once()


async def test_auth_failure(hass):
    from custom_components.iptime_cam.client import AuthenticationError
    with patch("custom_components.iptime_cam.config_flow.CameraClient") as factory:
        factory.return_value.authenticate = AsyncMock(side_effect=AuthenticationError("fixture"))
        result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {"next_step_id": "manual"})
        result = await hass.config_entries.flow.async_configure(result["flow_id"], DATA)
        assert result["errors"] == {"base": "invalid_auth"}


@pytest.mark.parametrize("has_ptz", [True, False])
async def test_entities_and_unload(hass, has_ptz):
    entry = MockConfigEntry(domain=DOMAIN, title="Test camera", unique_id=INFO["mac"], data=DATA)
    entry.add_to_hass(hass)
    with patch("custom_components.iptime_cam.CameraClient") as factory:
        client = factory.return_value
        client.authenticate = AsyncMock()
        client.info = AsyncMock(return_value=INFO)
        client.ptz_supported = AsyncMock(return_value=has_ptz)
        client.settings = AsyncMock(return_value={"speaker_volume": 5, "microphone_volume": 4, "night_vision": "auto"})
        client.ptz = AsyncMock()
        client.set_settings = AsyncMock()
        client.motion_settings = AsyncMock(return_value={"enabled": False, "blocks": "1"})
        client.set_motion_detection = AsyncMock()
        client.motion_events = AsyncMock(return_value=())
        client.stream_url.return_value = "rtsp://192.0.2.20:554/stream_ch00_0"
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        assert len(hass.states.async_all("camera")) == 1
        assert len(hass.states.async_all("binary_sensor")) == 1
        assert hass.states.async_all("binary_sensor")[0].state == "off"
        camera_id = hass.states.async_all("camera")[0].entity_id
        for service, enabled in (("enable_motion_detection", True), ("disable_motion_detection", False)):
            await hass.services.async_call("camera", service, {"entity_id": camera_id}, blocking=True)
            client.set_motion_detection.assert_awaited_with(enabled)
        assert len(hass.states.async_all("button")) == (5 if has_ptz else 0)
        assert len(hass.states.async_all("number")) == 2
        selectors = hass.states.async_all("select")
        assert len(selectors) == 1
        assert selectors[0].state == "auto"
        assert selectors[0].attributes["options"] == ["auto", "day", "night", "sched"]
        await hass.services.async_call("select", "select_option", {
            "entity_id": selectors[0].entity_id, "option": "night"
        }, blocking=True)
        client.set_settings.assert_awaited_once_with({"night_vision": "night"})
        if has_ptz:
            buttons = hass.states.async_all("button")
            await hass.services.async_call("button", "press", {"entity_id": buttons[0].entity_id}, blocking=True)
            client.ptz.assert_awaited_once()
        assert await hass.config_entries.async_unload(entry.entry_id)
        assert entry.entry_id not in hass.data[DOMAIN]


async def test_snapshot_uses_tcp_for_proxy(hass):
    from custom_components.iptime_cam.camera import IpTimeCamera
    source = "rtsp://owner:encoded%20password@192.0.2.3:18500/stream_ch00_0"
    camera = SimpleNamespace(hass=hass, coordinator=SimpleNamespace(client=SimpleNamespace(stream_url=lambda: source)))
    with patch("custom_components.iptime_cam.camera.async_get_image", new_callable=AsyncMock, return_value=b"jpeg") as image:
        assert await IpTimeCamera.async_camera_image(camera, 320, 180) == b"jpeg"
        args = image.call_args.args
        assert shlex.split(args[1]) == ["-rtsp_transport", "tcp", "-i", source]
