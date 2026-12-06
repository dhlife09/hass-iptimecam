"""Exercise HA availability, pulse expiry and polling lifecycle."""
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
pytest.importorskip("homeassistant")
try:
    from pytest_homeassistant.common import MockConfigEntry
except ModuleNotFoundError:
    from pytest_homeassistant_custom_component.common import MockConfigEntry
from homeassistant.helpers.update_coordinator import UpdateFailed
from custom_components.iptime_cam.binary_sensor import MotionCoordinator, MotionSensor
from custom_components.iptime_cam.client import CameraError, AuthenticationError


def make_coordinator(hass):
    entry = MockConfigEntry(domain="iptime_cam", unique_id="test", data={})
    entry.add_to_hass(hass)
    camera = SimpleNamespace(entry=entry, connection_error=None, data={"motion": {"enabled": True}},
                             client=SimpleNamespace(motion_events=AsyncMock(return_value=())))
    return MotionCoordinator(hass, camera)


async def test_native_motion_sensor_pulse_and_duplicate_history(hass):
    c = make_coordinator(hass)
    s = MotionSensor(c)
    with patch("custom_components.iptime_cam.binary_sensor.time.monotonic", return_value=100):
        await c.async_refresh()
    assert s.available and s.is_on is False
    c.camera.client.motion_events.return_value = ("2026-01-01_12:00:00",)
    with patch("custom_components.iptime_cam.binary_sensor.time.monotonic", return_value=110):
        await c.async_refresh()
    assert s.is_on is True
    assert s.extra_state_attributes["last_event_camera_time"] == "2026-01-01_12:00:00"
    with patch("custom_components.iptime_cam.binary_sensor.time.monotonic", return_value=140):
        await c.async_refresh()
    assert s.is_on is False
    await c.async_shutdown()


async def test_transport_failure_is_unavailable_then_rebaseline(hass):
    c = make_coordinator(hass)
    s = MotionSensor(c)
    await c.async_refresh()
    c.camera.client.motion_events.side_effect = CameraError("offline")
    await c.async_refresh()
    assert not s.available
    c.camera.client.motion_events.side_effect = None
    c.camera.client.motion_events.return_value = ("2026-01-01_12:00:00",)
    await c.async_refresh()
    assert s.available and s.is_on is False
    await c.async_shutdown()


async def test_auth_failure_does_not_repeat_login_until_reload(hass):
    c = make_coordinator(hass)
    c.camera.client.motion_events.side_effect = AuthenticationError("bad credentials")
    with pytest.raises(UpdateFailed):
        await c._async_update_data()
    with pytest.raises(UpdateFailed):
        await c._async_update_data()
    assert c.camera.client.motion_events.await_count == 1
    await c.async_shutdown()


async def test_shutdown_unschedules_poll(hass):
    c = make_coordinator(hass)
    await c.async_refresh()
    unsub = c.async_add_listener(lambda: None)
    assert c._unsub_refresh is not None
    unsub()
    assert c._unsub_refresh is None
    await c.async_shutdown()
