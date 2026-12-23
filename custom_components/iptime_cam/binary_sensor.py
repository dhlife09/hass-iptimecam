"""Motion occurrence sensor using the camera's local event history."""
from datetime import timedelta
import logging
import time

from homeassistant.components.binary_sensor import BinarySensorEntity, BinarySensorDeviceClass
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, CoordinatorEntity, UpdateFailed

from .client import CameraError, AuthenticationError, CaptchaRequired
from .const import DOMAIN
from .motion import MotionTracker

LOGGER = logging.getLogger(__name__)


class MotionCoordinator(DataUpdateCoordinator):
    """One small HTTP query per ten seconds, only while the sensor is enabled."""

    def __init__(self, hass, camera):
        super().__init__(hass, LOGGER, name=f"{DOMAIN}_motion", config_entry=camera.entry,
                         update_interval=timedelta(seconds=10))
        self.camera = camera
        self.tracker = MotionTracker()
        self.auth_failed = False

    async def _async_update_data(self):
        if self.auth_failed or self.camera.connection_error in {"invalid_auth", "captcha_required"}:
            self.tracker.reset_baseline()
            raise UpdateFailed("Camera motion authentication requires attention")
        try:
            events = await self.camera.client.motion_events()
        except (CameraError, OSError, TimeoutError) as err:
            self.tracker.reset_baseline()
            if isinstance(err, AuthenticationError) and not isinstance(err, CaptchaRequired):
                # Do not repeatedly attempt a bad password every ten seconds.
                # Reconfiguration/reloading the entry starts a fresh coordinator.
                self.auth_failed = True
            raise UpdateFailed("Camera motion event history is unavailable") from err
        return {"detected": self.tracker.update(events, time.monotonic()),
                "last_event": self.tracker.last_event}


async def async_setup_entry(hass, entry, async_add_entities):
    camera = entry.runtime_data
    coordinator = MotionCoordinator(hass, camera)
    # A failed event endpoint must not prevent video/control from loading.
    await coordinator.async_refresh()
    async_add_entities([MotionSensor(coordinator)])


class MotionSensor(CoordinatorEntity, BinarySensorEntity):
    _attr_has_entity_name = True
    _attr_translation_key = "motion"
    _attr_device_class = BinarySensorDeviceClass.MOTION

    def __init__(self, coordinator):
        super().__init__(coordinator)
        camera = coordinator.camera
        self._attr_unique_id = f"{camera.entry.unique_id}_motion"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, camera.entry.unique_id)})

    @property
    def is_on(self):
        return self.coordinator.data.get("detected") if self.coordinator.data else None

    @property
    def extra_state_attributes(self):
        return {"last_event_camera_time": (self.coordinator.data or {}).get("last_event"),
                "detection_enabled": self.coordinator.camera.data.get("motion", {}).get("enabled"),
                "clear_after_seconds": 30, "poll_interval_seconds": 10}
