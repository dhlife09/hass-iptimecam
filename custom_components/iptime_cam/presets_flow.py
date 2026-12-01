"""Native integration options for adding, editing and removing coordinate presets."""
import voluptuous as vol
from homeassistant.helpers import selector

from .client import CameraError
from .const import DOMAIN
from .presets import delete_preset_options, get_presets, preset_options


async def async_step_presets(flow, user_input=None):
    entry = flow.config_entry
    coordinator = flow.hass.data.get(DOMAIN, {}).get(entry.entry_id)
    if coordinator is None or not coordinator.has_ptz:
        return flow.async_abort(reason="ptz_unavailable")
    stage = getattr(flow, "_preset_stage", "choose")
    presets = get_presets(entry)
    errors = {}
    if stage == "choose":
        if user_input is not None:
            action = user_input.get("action")
            selected = next((p for p in presets if p["id"] == user_input.get("preset_id")), None)
            if action in {"edit", "delete"} and selected is None:
                errors["base"] = "preset_required"
            elif action == "delete":
                flow._preset_selected = selected
                flow._preset_stage = "delete"
                return await async_step_presets(flow)
            elif action in {"add", "edit"}:
                flow._preset_selected = selected if action == "edit" else None
                flow._preset_stage = "edit"
                return await async_step_presets(flow)
            else:
                errors["base"] = "invalid_selection"
        fields = {vol.Required("action", default="add"): selector.SelectSelector(
            selector.SelectSelectorConfig(options=["add", "edit", "delete"], translation_key="preset_action"))}
        if presets:
            fields[vol.Optional("preset_id")] = vol.In({p["id"]: p["name"] for p in presets})
        return flow.async_show_form(step_id="presets", data_schema=vol.Schema(fields), errors=errors)
    selected = getattr(flow, "_preset_selected", None)
    if stage == "delete":
        if user_input is not None and user_input.get("confirm"):
            try:
                options = delete_preset_options(entry, selected["id"])
            except ValueError:
                return flow.async_abort(reason="preset_missing")
            return flow.async_create_entry(title="", data=options)
        return flow.async_show_form(step_id="presets", data_schema=vol.Schema({
            vol.Required("confirm", default=False): bool,
        }), description_placeholders={"preset_name": selected["name"]})
    defaults = dict(user_input or selected or {"name": "", "x": 0, "y": 0})
    if user_input is not None:
        try:
            coords = (await coordinator.client.ptz_position()) if user_input.get("capture_current") else user_input
            options = preset_options(entry, user_input["name"], coords["x"], coords["y"], selected["id"] if selected else None)
        except (CameraError, OSError, TimeoutError):
            errors["base"] = "cannot_connect"
        except ValueError:
            errors["base"] = "invalid_preset"
        else:
            return flow.async_create_entry(title="", data=options)
    return flow.async_show_form(step_id="presets", data_schema=vol.Schema({
        vol.Required("name", default=defaults.get("name", "")): str,
        vol.Required("capture_current", default=defaults.get("capture_current", False)): bool,
        vol.Required("x", default=defaults.get("x", 0)): vol.All(vol.Coerce(int), vol.Range(min=0, max=355)),
        vol.Required("y", default=defaults.get("y", 0)): vol.All(vol.Coerce(int), vol.Range(min=0, max=90)),
    }), errors=errors)
