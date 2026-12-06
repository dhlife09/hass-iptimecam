"""Action validation and delegation without modifying physical cameras."""
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

pytest.importorskip("homeassistant")
import voluptuous as vol
from homeassistant.core import Context
from homeassistant.exceptions import HomeAssistantError

from custom_components.iptime_cam.actions import async_register_actions
from custom_components.iptime_cam.client import CameraError
from custom_components.iptime_cam.const import DOMAIN


@pytest.fixture
def action_camera(hass):
    coordinator = SimpleNamespace(
        data={"settings": {"microphone_volume": 0, "speaker_volume": 4}},
        client=SimpleNamespace(set_settings=AsyncMock()),
        async_request_refresh=AsyncMock(), camera_entity="camera.fixture",
    )
    hass.data[DOMAIN] = {"fixture": coordinator}
    async_register_actions(hass)
    return coordinator


@pytest.mark.parametrize("key", ["microphone_volume", "speaker_volume"])
@pytest.mark.parametrize("level", [0, 10])
async def test_volume_updates_only_requested_setting(hass, action_camera, key, level):
    await hass.services.async_call(DOMAIN, f"set_{key}", {
        "entry_id": "fixture", "volume": level,
    }, blocking=True)
    action_camera.client.set_settings.assert_awaited_once_with({key: level})
    action_camera.async_request_refresh.assert_awaited_once()


@pytest.mark.parametrize("level", [-1, 11, 1.5, True, "5"])
async def test_invalid_volume_never_reaches_camera(hass, action_camera, level):
    with pytest.raises(vol.Invalid):
        await hass.services.async_call(DOMAIN, "set_microphone_volume", {
            "entry_id": "fixture", "volume": level,
        }, blocking=True)
    action_camera.client.set_settings.assert_not_awaited()


async def test_unloaded_and_unsupported_camera_rejected(hass, action_camera):
    with pytest.raises(HomeAssistantError, match="No loaded"):
        await hass.services.async_call(DOMAIN, "set_microphone_volume", {
            "entry_id": "missing", "volume": 1,
        }, blocking=True)
    action_camera.data["settings"]["microphone_volume"] = None
    with pytest.raises(HomeAssistantError, match="does not expose"):
        await hass.services.async_call(DOMAIN, "set_microphone_volume", {
            "entry_id": "fixture", "volume": 1,
        }, blocking=True)
    action_camera.client.set_settings.assert_not_awaited()


async def test_volume_error_is_reported(hass, action_camera):
    action_camera.client.set_settings.side_effect = CameraError("fixture")
    with pytest.raises(HomeAssistantError, match="volume update failed"):
        await hass.services.async_call(DOMAIN, "set_speaker_volume", {
            "entry_id": "fixture", "volume": 1,
        }, blocking=True)
    action_camera.async_request_refresh.assert_not_awaited()


async def test_snapshot_uses_native_service_and_preserves_context(hass, action_camera):
    capture = AsyncMock()
    hass.services.async_register("camera", "snapshot", capture)
    context = Context()
    await hass.services.async_call(DOMAIN, "snapshot", {
        "entry_id": "fixture", "filename": "/config/snapshots/test.jpg",
    }, blocking=True, context=context)
    call = capture.call_args.args[0]
    assert call.data == {"entity_id": "camera.fixture", "filename": "/config/snapshots/test.jpg"}
    assert call.context is context
    capture.side_effect = HomeAssistantError("Cannot write file")
    with pytest.raises(HomeAssistantError, match="Cannot write file"):
        await hass.services.async_call(DOMAIN, "snapshot", {
            "entry_id": "fixture", "filename": "/forbidden/test.jpg",
        }, blocking=True)
