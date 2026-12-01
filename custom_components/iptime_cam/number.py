"""Microphone and speaker levels with a full form-preserving update."""
from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.helpers.entity import EntityCategory
from homeassistant.exceptions import HomeAssistantError

from .client import CameraError
from .entity import IpTimeEntity


async def async_setup_entry(hass, entry, async_add_entities):
    coordinator = entry.runtime_data
    async_add_entities([Volume(coordinator, key) for key in ("microphone_volume", "speaker_volume") if coordinator.data["settings"].get(key) is not None])


class Volume(IpTimeEntity, NumberEntity):
    _attr_entity_category = EntityCategory.CONFIG
    _attr_mode = NumberMode.SLIDER
    _attr_native_step = 1
    _attr_native_min_value = 0
    _attr_native_max_value = 10

    def __init__(self, coordinator, key):
        super().__init__(coordinator, key)
        self.key = key
        self._attr_name = key.replace("_", " ").capitalize()

    @property
    def native_value(self):
        return self.coordinator.data["settings"].get(self.key)

    async def async_set_native_value(self, value):
        try:
            await self.coordinator.client.set_settings({self.key: int(value)})
        except CameraError as err:
            raise HomeAssistantError("Camera setting update failed") from err
        await self.coordinator.async_request_refresh()
