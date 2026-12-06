"""Populate action selectors with the currently loaded cameras' saved positions."""
from copy import deepcopy

from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.service import async_get_all_descriptions, async_set_service_schema

from .const import DOMAIN
from .presets import get_presets


async def async_refresh_preset_selectors(hass):
    descriptions = (await async_get_all_descriptions(hass)).get(DOMAIN, {})
    registry = dr.async_get(hass)
    options = []
    for coordinator in hass.data.get(DOMAIN, {}).values():
        entry = coordinator.entry
        device = registry.async_get_device(identifiers={(DOMAIN, entry.unique_id)})
        name = (device.name_by_user or device.name) if device else entry.title
        options.extend({"value": p["id"], "label": f"{name} / {p['name']}"} for p in get_presets(entry))
    for service in ("move_to_preset", "save_preset", "delete_preset"):
        if service not in descriptions:
            continue
        description = deepcopy(descriptions[service])
        description["fields"]["preset_id"]["selector"] = {
            "select": {"options": options, "mode": "dropdown", "custom_value": False}
        }
        async_set_service_schema(hass, DOMAIN, service, description)
