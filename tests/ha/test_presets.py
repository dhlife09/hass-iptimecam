"""Native HA preset entities, service persistence and options flows."""
from unittest.mock import AsyncMock, patch

import pytest

pytest.importorskip("homeassistant")

from homeassistant.helpers import entity_registry as er
try:
    from pytest_homeassistant.common import MockConfigEntry
except ModuleNotFoundError:
    from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.iptime_cam.const import DOMAIN

DATA = {"host": "192.0.2.30", "http_port": 80, "username": "owner", "password": "fixture",
        "rtsp_host": "192.0.2.30", "rtsp_port": 554, "stream": 0}
PRESET = {"id": "window", "name": "Window", "x": 173, "y": 22}


@pytest.fixture
async def preset_camera(hass):
    entry = MockConfigEntry(domain=DOMAIN, title="Fixture", unique_id="fixture-preset-camera",
                            data=DATA, options={"presets": [PRESET]})
    entry.add_to_hass(hass)
    with patch("custom_components.iptime_cam.CameraClient") as factory:
        client = factory.return_value
        client.authenticate = AsyncMock()
        client.info = AsyncMock(return_value={"model": "C200", "name": "Fixture"})
        client.settings = AsyncMock(return_value={"speaker_volume": 0, "microphone_volume": 0, "night_vision": "auto"})
        client.motion_settings = AsyncMock(return_value={"enabled": False, "blocks": "1"})
        client.motion_events = AsyncMock(return_value=())
        client.ptz_supported = AsyncMock(return_value=True)
        client.ptz_position = AsyncMock(return_value={"x": 183, "y": 30})
        client.move_to = AsyncMock()
        client.stream_url.return_value = "rtsp://192.0.2.30:554/stream_ch00_0"
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        yield entry, client
        await hass.config_entries.async_unload(entry.entry_id)


async def test_native_preset_button_and_deletion_remove_registry_entry(hass, preset_camera):
    entry, client = preset_camera
    registry = er.async_get(hass)
    entity_id = registry.async_get_entity_id("button", DOMAIN, f"{entry.unique_id}_preset_window")
    assert entity_id is not None
    assert hass.states.get(entity_id).attributes["entry_id"] == entry.entry_id
    assert hass.states.get(entity_id).attributes["preset_id"] == "window"
    await hass.services.async_call("button", "press", {"entity_id": entity_id}, blocking=True)
    client.move_to.assert_awaited_once_with(173, 22)
    await hass.services.async_call(DOMAIN, "delete_preset", {"entry_id": entry.entry_id, "preset_id": "window"}, blocking=True)
    await hass.async_block_till_done()
    assert entry.options["presets"] == []
    assert registry.async_get(entity_id) is None
    assert hass.states.get(entity_id) is None


async def test_save_current_position_service_persists_without_moving(hass, preset_camera):
    entry, client = preset_camera
    await hass.services.async_call(DOMAIN, "save_preset", {
        "entry_id": entry.entry_id, "name": "Door", "capture_current": True,
    }, blocking=True)
    await hass.async_block_till_done()
    assert len(entry.options["presets"]) == 2
    assert entry.options["presets"][1]["name"] == "Door"
    assert entry.options["presets"][1]["x"] == 183
    client.ptz_position.assert_awaited_once()
    client.move_to.assert_not_awaited()


async def test_options_add_and_edit_keep_preset_identity(hass, preset_camera):
    entry, client = preset_camera
    flow = await hass.config_entries.options.async_init(entry.entry_id)
    flow = await hass.config_entries.options.async_configure(flow["flow_id"], {"next_step_id": "presets"})
    flow = await hass.config_entries.options.async_configure(flow["flow_id"], {"action": "edit", "preset_id": "window"})
    assert flow["step_id"] == "presets"
    flow = await hass.config_entries.options.async_configure(flow["flow_id"], {"name": "Window adjusted", "capture_current": False, "x": 170, "y": 25})
    assert flow["type"] == "create_entry"
    await hass.async_block_till_done()
    assert entry.options["presets"] == [{"id": "window", "name": "Window adjusted", "x": 170, "y": 25}]
    client.move_to.assert_not_awaited()


async def test_action_selector_lists_names_and_refreshes_after_edit(hass, preset_camera):
    from homeassistant.helpers.service import async_get_all_descriptions
    from custom_components.iptime_cam.preset_selectors import async_refresh_preset_selectors
    entry, _ = preset_camera
    descriptions = await async_get_all_descriptions(hass)
    for service in ('move_to_preset', 'save_preset', 'delete_preset'):
        options = descriptions[DOMAIN][service]['fields']['preset_id']['selector']['select']['options']
        assert options == [{'value': 'window', 'label': 'Fixture / Window'}]
    hass.config_entries.async_update_entry(entry, options={'presets': [{**PRESET, 'name': 'Renamed'}]})
    await hass.async_block_till_done()
    await async_refresh_preset_selectors(hass)
    descriptions = await async_get_all_descriptions(hass)
    assert descriptions[DOMAIN]['move_to_preset']['fields']['preset_id']['selector']['select']['options'] == [{'value': 'window', 'label': 'Fixture / Renamed'}]
