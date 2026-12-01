"""Remote bridge flow tests using HA fixtures and mocked LAN search."""

from unittest.mock import AsyncMock, patch

import pytest

pytest.importorskip("homeassistant")

from homeassistant import config_entries
from homeassistant.data_entry_flow import FlowResultType
try:
    from pytest_homeassistant.common import MockConfigEntry
except ModuleNotFoundError:
    from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.iptime_cam.const import DOMAIN
from custom_components.iptime_cam.discovery import DiscoveryBridgeError

DEVICE = {"host": "192.0.2.20", "http_port": 80, "model": "ipTIME C200", "name": "Test camera", "serial": "0042", "default_admin": 0}
INFO = {"model": "C200", "name": "Test camera", "mac": "00:11:22:33:44:55"}
CAMERA_DATA = {"host": "100.64.0.10", "http_port": 18000, "username": "owner", "password": "fixture-password", "rtsp_host": "100.64.0.10", "rtsp_port": 18500, "stream": 0}
BRIDGE_DATA = {"bridge_url": "http://100.64.0.10:29702", "bridge_token": "x" * 32}


async def open_bridge(hass):
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    return await hass.config_entries.flow.async_configure(result["flow_id"], {"next_step_id": "bridge"})


async def test_bridge_selection_uses_editable_camera_endpoints_and_discards_token(hass):
    with patch("custom_components.iptime_cam.config_flow.discover_via_bridge", new=AsyncMock(return_value=[DEVICE])), patch("custom_components.iptime_cam.config_flow.CameraClient") as factory, patch("custom_components.iptime_cam.async_setup_entry", return_value=True):
        factory.return_value.authenticate = AsyncMock()
        factory.return_value.info = AsyncMock(return_value=INFO)
        result = await open_bridge(hass)
        result = await hass.config_entries.flow.async_configure(result["flow_id"], BRIDGE_DATA)
        assert result["step_id"] == "select_camera"
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {"camera": "0"})
        assert result["step_id"] == "manual"
        result = await hass.config_entries.flow.async_configure(result["flow_id"], CAMERA_DATA)
        assert result["type"] == FlowResultType.CREATE_ENTRY
        assert result["data"] == CAMERA_DATA
        assert "bridge_token" not in result["data"]


async def test_bridge_failure_returns_form_without_token_default(hass):
    with patch("custom_components.iptime_cam.config_flow.discover_via_bridge", new=AsyncMock(side_effect=DiscoveryBridgeError("fixture"))):
        result = await open_bridge(hass)
        result = await hass.config_entries.flow.async_configure(result["flow_id"], BRIDGE_DATA)
        assert result["step_id"] == "bridge"
        assert result["errors"] == {"base": "discovery_failed"}
        assert BRIDGE_DATA["bridge_token"] not in repr(result)


async def test_bridge_rejects_public_url_before_network(hass):
    with patch("custom_components.iptime_cam.config_flow.discover_via_bridge", new=AsyncMock()) as discover:
        result = await open_bridge(hass)
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {**BRIDGE_DATA, "bridge_url": "http://8.8.8.8"})
        assert result["errors"] == {"base": "invalid_bridge"}
        discover.assert_not_awaited()


async def test_duplicate_endpoint_aborts_before_camera_login(hass):
    entry = MockConfigEntry(domain=DOMAIN, title="Test camera", unique_id=INFO["mac"], data=CAMERA_DATA)
    entry.add_to_hass(hass)
    with patch("custom_components.iptime_cam.config_flow.CameraClient") as factory:
        result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {"next_step_id": "manual"})
        result = await hass.config_entries.flow.async_configure(result["flow_id"], CAMERA_DATA)
        assert result["type"] == FlowResultType.ABORT
        assert result["reason"] == "already_configured"
        factory.assert_not_called()
