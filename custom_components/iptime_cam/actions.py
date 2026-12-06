"""Camera-specific actions with explicit controls and storage semantics."""
import voluptuous as vol

from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.service import async_register_admin_service

from .client import CameraError
from .const import DOMAIN

NIGHT_MODES = ("auto", "day", "night", "sched")


def async_register_actions(hass):
    def camera(call):
        coordinator = hass.data[DOMAIN].get(call.data["entry_id"])
        if coordinator is None:
            raise HomeAssistantError("No loaded camera with that entry ID")
        return coordinator

    async def volume(call):
        coordinator = camera(call)
        key = call.service.removeprefix("set_")
        if coordinator.data.get("settings", {}).get(key) is None:
            raise HomeAssistantError("This camera does not expose that volume setting")
        try:
            await coordinator.client.set_settings({key: call.data["volume"]})
        except (CameraError, OSError, TimeoutError) as err:
            raise HomeAssistantError("Camera volume update failed") from err
        await coordinator.async_request_refresh()

    for service in ("set_microphone_volume", "set_speaker_volume"):
        async_register_admin_service(hass, DOMAIN, service, volume, vol.Schema({
            vol.Required("entry_id"): str,
            vol.Required("volume"): vol.All(
                lambda value: value if type(value) is int else _invalid_volume(),
                vol.Range(min=0, max=10),
            ),
        }))

    async def night_vision(call):
        coordinator = camera(call)
        try:
            # Read the camera, not a potentially stale polling result, for toggles.
            settings = await coordinator.client.settings()
            current = settings.get("night_vision")
            if current not in NIGHT_MODES:
                raise HomeAssistantError("This camera does not expose night vision control")
            mode = call.data.get("mode")
            if call.service == "toggle_night_vision":
                mode = "day" if current == "night" else "night"
            await coordinator.client.set_settings({"night_vision": mode})
        except (CameraError, OSError, TimeoutError) as err:
            raise HomeAssistantError("Camera night vision update failed") from err
        await coordinator.async_request_refresh()

    async_register_admin_service(hass, DOMAIN, "set_night_vision", night_vision, vol.Schema({
        vol.Required("entry_id"): str,
        vol.Required("mode"): vol.In(NIGHT_MODES),
    }))
    async_register_admin_service(hass, DOMAIN, "toggle_night_vision", night_vision, vol.Schema({
        vol.Required("entry_id"): str,
    }))

    async def snapshot(call):
        coordinator = camera(call)
        entity_id = getattr(coordinator, "camera_entity", None)
        if not entity_id:
            raise HomeAssistantError("Camera entity is not ready")
        # Delegate path allowlisting, permissions, image capture and errors to HA.
        await hass.services.async_call("camera", "snapshot", {
            "entity_id": entity_id, "filename": call.data["filename"],
        }, blocking=True, context=call.context)

    async_register_admin_service(hass, DOMAIN, "snapshot", snapshot, vol.Schema({
        vol.Required("entry_id"): str,
        vol.Required("filename"): vol.All(str, vol.Length(min=1)),
    }))


def _invalid_volume():
    raise vol.Invalid("Volume must be an integer from 0 to 10")
