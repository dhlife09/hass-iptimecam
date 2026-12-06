"""Night vision modes."""
from homeassistant.components.select import SelectEntity
from homeassistant.helpers.entity import EntityCategory
from homeassistant.exceptions import HomeAssistantError

from .client import CameraError
from .entity import IpTimeEntity

NIGHT_VISION_MODES = ("auto", "day", "night", "sched")


async def async_setup_entry(hass, entry, async_add_entities):
    coordinator = entry.runtime_data
    if coordinator.data["settings"].get("night_vision") in NIGHT_VISION_MODES:
        async_add_entities([NightVision(coordinator)])


class NightVision(IpTimeEntity, SelectEntity):
    _attr_entity_category = EntityCategory.CONFIG
    _attr_translation_key = "night_vision"
    _attr_options = list(NIGHT_VISION_MODES)

    def __init__(self, coordinator):
        super().__init__(coordinator, "night_vision")

    @property
    def current_option(self):
        return self.coordinator.data["settings"].get("night_vision")

    async def async_select_option(self, option):
        try:
            await self.coordinator.client.set_settings({"night_vision": option})
        except CameraError as err:
            raise HomeAssistantError("Camera setting update failed") from err
        await self.coordinator.async_request_refresh()
