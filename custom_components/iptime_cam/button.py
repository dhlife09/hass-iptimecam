"""Discrete, firmware-supported PTZ commands."""
from homeassistant.components.button import ButtonEntity
from homeassistant.exceptions import HomeAssistantError

from .client import CameraError
from .entity import IpTimeEntity


async def async_setup_entry(hass, entry, async_add_entities):
    if entry.runtime_data.has_ptz:
        async_add_entities([PTZButton(entry.runtime_data, direction) for direction in ("left", "up", "right", "down", "center")])


class PTZButton(IpTimeEntity, ButtonEntity):
    def __init__(self, coordinator, direction):
        super().__init__(coordinator, f"ptz_{direction}")
        self.direction = direction
        self._attr_name = f"PTZ {direction}"
        self._attr_icon = "mdi:pan"

    async def async_press(self):
        try:
            await self.coordinator.client.ptz(self.direction)
        except CameraError as err:
            raise HomeAssistantError("Camera PTZ command failed") from err
