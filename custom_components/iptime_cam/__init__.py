"""ipTIME local camera integration."""
import hashlib
from pathlib import Path

import voluptuous as vol
from homeassistant.components.http import StaticPathConfig
from homeassistant.components.frontend import add_extra_js_url
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady, HomeAssistantError
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.service import async_register_admin_service
from homeassistant.const import EVENT_HOMEASSISTANT_STOP

from .client import CameraClient, CameraError, AuthenticationError, CaptchaRequired
from .const import DOMAIN, PLATFORMS, CARD_URL
from .coordinator import CameraCoordinator


async def async_setup(hass, config):
    from .websocket import async_register
    from .audio import CameraAudioView

    hass.data.setdefault(DOMAIN, {})
    card_path = Path(__file__).parent / "frontend" / "iptime-camera-card.js"
    card_bytes = await hass.async_add_executor_job(card_path.read_bytes)
    card_version = hashlib.sha256(card_bytes).hexdigest()[:16]
    await hass.http.async_register_static_paths([
        StaticPathConfig(CARD_URL, str(card_path), False)
    ])
    add_extra_js_url(hass, f"{CARD_URL}?v={card_version}")
    audio_view = CameraAudioView(hass)
    hass.data[f"{DOMAIN}_audio"] = audio_view
    hass.http.register_view(audio_view)

    async def stop_audio(event):
        await audio_view.close_all()

    hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, stop_audio)
    async_register(hass)

    async def ptz(call):
        coordinator = hass.data[DOMAIN].get(call.data["entry_id"])
        if coordinator is None or not coordinator.has_ptz:
            raise HomeAssistantError("No loaded PTZ camera with that entry ID")
        try:
            await coordinator.client.ptz(call.data["direction"])
        except CameraError as err:
            raise HomeAssistantError("Camera PTZ command failed") from err

    async_register_admin_service(hass, DOMAIN, "ptz", ptz, vol.Schema({
        vol.Required("entry_id"): str,
        vol.Required("direction"): vol.In(["left", "right", "up", "down", "center"]),
    }))
    return True


async def async_setup_entry(hass, entry):
    if entry.data.get("kind") == "setup_tools":
        return True
    client = CameraClient(async_get_clientsession(hass), **dict(entry.data))
    coordinator = CameraCoordinator(hass, entry, client)
    try:
        await client.authenticate()
        await coordinator.async_config_entry_first_refresh()
        coordinator.has_ptz = await client.ptz_supported()
    except (AuthenticationError, CaptchaRequired) as err:
        raise ConfigEntryAuthFailed("Camera authentication failed") from err
    except (CameraError, OSError, TimeoutError) as err:
        raise ConfigEntryNotReady("Camera is unavailable") from err
    entry.runtime_data = coordinator
    hass.data[DOMAIN][entry.entry_id] = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass, entry):
    if entry.data.get("kind") == "setup_tools":
        return True
    if unloaded := await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        hass.data[DOMAIN].pop(entry.entry_id, None)
        await hass.data[f"{DOMAIN}_audio"].close_entry(entry.entry_id)
    return unloaded
