"""Discrete, firmware-supported PTZ commands."""
from homeassistant.components.button import ButtonEntity
from homeassistant.exceptions import HomeAssistantError

from .client import CameraError
from .entity import IpTimeEntity
from .presets import get_presets, move_to_preset


async def async_setup_entry(hass, entry, async_add_entities):
    if entry.runtime_data.has_ptz:
        async_add_entities([
            *[PTZButton(entry.runtime_data, direction) for direction in ("left", "up", "right", "down", "center")],
            *[PresetButton(entry.runtime_data, preset) for preset in get_presets(entry)],
        ])


class PTZButton(IpTimeEntity, ButtonEntity):
    def __init__(self, coordinator, direction):
        super().__init__(coordinator, f"ptz_{direction}")
        self.direction = direction
        self._attr_translation_key = f"ptz_{direction}"
        self._attr_icon = "mdi:pan"

    async def async_press(self):
        try:
            await self.coordinator.client.ptz(self.direction)
        except CameraError as err:
            raise HomeAssistantError("Camera PTZ command failed") from err


class PresetButton(IpTimeEntity, ButtonEntity):
    """A stable automation target for a named position stored in HA."""

    def __init__(self, coordinator, preset):
        super().__init__(coordinator, f"preset_{preset['id']}")
        self.preset_id = preset["id"]
        self._attr_name = preset["name"]
        self._attr_icon = "mdi:map-marker"

    @property
    def extra_state_attributes(self):
        return {"entry_id": self.coordinator.entry.entry_id, "preset_id": self.preset_id}

    async def async_press(self):
        try:
            await move_to_preset(self.coordinator, self.preset_id)
        except (CameraError, ValueError) as err:
            raise HomeAssistantError("Camera preset move failed") from err
