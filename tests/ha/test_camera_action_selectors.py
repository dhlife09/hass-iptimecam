"""Core service handlers remain intact while the UI excludes unsupported cameras."""
from copy import deepcopy

import pytest

pytest.importorskip("homeassistant")

from homeassistant.components.camera import CameraEntityFeature
from homeassistant.helpers.service import async_get_all_descriptions, async_set_service_schema
from homeassistant.setup import async_setup_component

from custom_components.iptime_cam.camera_action_selectors import (
    async_apply_camera_power_target_filter,
    async_restore_camera_power_target_filter,
)


def normalized(description):
    result = deepcopy(description)
    result.setdefault("name", "")
    result.setdefault("description", "")
    result.setdefault("fields", {})
    return result


async def test_power_filter_is_capability_based_and_reversible(hass):
    assert await async_setup_component(hass, "camera", {})
    before = deepcopy((await async_get_all_descriptions(hass))["camera"])
    handlers = hass.services.async_services()["camera"].copy()

    await async_apply_camera_power_target_filter(hass)
    after = (await async_get_all_descriptions(hass))["camera"]
    for service in ("turn_on", "turn_off"):
        expected = normalized(before[service])
        expected["target"]["entity"][0]["supported_features"] = [int(CameraEntityFeature.ON_OFF)]
        assert after[service] == expected
        assert hass.services.async_services()["camera"][service] is handlers[service]
        # STREAM-only ipTIME cameras are excluded; power-capable cameras remain eligible.
        required = after[service]["target"]["entity"][0]["supported_features"][0]
        assert not int(CameraEntityFeature.STREAM) & required
        assert int(CameraEntityFeature.STREAM | CameraEntityFeature.ON_OFF) & required
    for service in set(before) - {"turn_on", "turn_off"}:
        assert after[service] == before[service]

    await async_apply_camera_power_target_filter(hass)  # Two cameras or entry reload.
    await async_restore_camera_power_target_filter(hass)
    restored = (await async_get_all_descriptions(hass))["camera"]
    for service in ("turn_on", "turn_off"):
        assert restored[service] == normalized(before[service])
    await async_restore_camera_power_target_filter(hass)  # Repeated teardown is harmless.


async def test_existing_core_or_third_party_feature_filter_is_untouched(hass):
    assert await async_setup_component(hass, "camera", {})
    custom = {
        "name": "Power control", "description": "Existing description",
        "target": {"entity": {"domain": "camera", "supported_features": [["camera.CameraEntityFeature.ON_OFF", "camera.CameraEntityFeature.STREAM"]]}},
        "fields": {"example": {"description": "Existing field"}},
    }
    async_set_service_schema(hass, "camera", "turn_on", custom)
    before = deepcopy((await async_get_all_descriptions(hass))["camera"]["turn_on"])
    await async_apply_camera_power_target_filter(hass)
    await async_restore_camera_power_target_filter(hass)
    assert (await async_get_all_descriptions(hass))["camera"]["turn_on"] == before


async def test_unload_does_not_overwrite_subsequent_schema_changes(hass):
    assert await async_setup_component(hass, "camera", {})
    await async_apply_camera_power_target_filter(hass)
    custom = deepcopy((await async_get_all_descriptions(hass))["camera"]["turn_off"])
    custom["description"] = "Changed after the ipTIME adjustment"
    custom["target"]["entity"][0]["supported_features"] = ["camera.CameraEntityFeature.ON_OFF"]
    async_set_service_schema(hass, "camera", "turn_off", custom)
    before = deepcopy((await async_get_all_descriptions(hass))["camera"]["turn_off"])
    await async_restore_camera_power_target_filter(hass)
    assert (await async_get_all_descriptions(hass))["camera"]["turn_off"] == before


async def test_no_camera_services_is_a_noop(hass):
    await async_apply_camera_power_target_filter(hass)
    await async_restore_camera_power_target_filter(hass)
    assert not hass.services.has_service("camera", "turn_on")
