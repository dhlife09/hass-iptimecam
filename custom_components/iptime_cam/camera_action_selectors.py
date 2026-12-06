"""Describe camera power targets using HA's existing ON_OFF capability flag.

Some HA releases expose every camera in the power-action picker even though
CameraEntityFeature.ON_OFF exists. This changes only the frontend service
description; core service handlers and hand-written automation YAML are intact.
"""
from copy import deepcopy

from homeassistant.components.camera import CameraEntityFeature
from homeassistant.helpers.service import async_get_all_descriptions, async_set_service_schema

from .const import DOMAIN

_DATA_KEY = f"{DOMAIN}_camera_power_selectors"
_DESCRIPTION_KEYS = {"name", "description", "fields", "target", "response"}


async def async_apply_camera_power_target_filter(hass):
    """Add a capability filter only where core has no existing feature filter."""
    descriptions = (await async_get_all_descriptions(hass)).get("camera", {})
    saved = hass.data.setdefault(_DATA_KEY, {})
    for service in ("turn_on", "turn_off"):
        original = descriptions.get(service)
        if original is None or set(original) - _DESCRIPTION_KEYS:
            continue
        target = original.get("target", {})
        if not isinstance(target, dict):
            continue
        entities = target.get("entity")
        filters = entities if isinstance(entities, list) else [entities]
        if not filters or any(not isinstance(entity, dict) or entity.get("domain") not in ("camera", ["camera"]) for entity in filters):
            continue
        # Respect newer core definitions and filters installed by other integrations.
        if any("supported_features" in entity for entity in filters):
            continue
        description = deepcopy(original)
        modified = description["target"]["entity"]
        for entity in modified if isinstance(modified, list) else [modified]:
            entity["supported_features"] = ["camera.CameraEntityFeature.ON_OFF"]
        async_set_service_schema(hass, "camera", service, description)
        # The helper normalizes absent names/descriptions to empty strings.
        current = (await async_get_all_descriptions(hass))["camera"][service]
        # Older HA stores dynamic schemas verbatim; newer HA validates enum
        # names into numeric masks. Normalize only the older verbatim result.
        current_entities = current.get("target", {}).get("entity", [])
        current_filters = current_entities if isinstance(current_entities, list) else [current_entities]
        if any(entity.get("supported_features") == ["camera.CameraEntityFeature.ON_OFF"] for entity in current_filters):
            normalized = deepcopy(current)
            targets = normalized["target"]["entity"]
            for entity in targets if isinstance(targets, list) else [targets]:
                entity["supported_features"] = [int(CameraEntityFeature.ON_OFF)]
            async_set_service_schema(hass, "camera", service, normalized)
            current = (await async_get_all_descriptions(hass))["camera"][service]
        saved[service] = {"original": deepcopy(original), "applied": deepcopy(current)}


async def async_restore_camera_power_target_filter(hass):
    """Restore our description after the last ipTIME camera unloads, if untouched."""
    saved = hass.data.pop(_DATA_KEY, {})
    if not saved:
        return
    descriptions = (await async_get_all_descriptions(hass)).get("camera", {})
    for service, record in saved.items():
        if descriptions.get(service) == record["applied"]:
            async_set_service_schema(hass, "camera", service, record["original"])
