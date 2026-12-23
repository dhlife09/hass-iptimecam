"""ipTIME local camera integration."""
import hashlib
from pathlib import Path

from aiohttp import web
import voluptuous as vol
from homeassistant.components.http import HomeAssistantView, StaticPathConfig
from homeassistant.components.frontend import add_extra_js_url
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady, HomeAssistantError
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.service import async_register_admin_service
from homeassistant.helpers import entity_registry as er
from homeassistant.const import EVENT_HOMEASSISTANT_STOP

from .client import CameraClient, CameraError, AuthenticationError, CaptchaRequired
from .const import DOMAIN, PLATFORMS, CARD_URL
from .coordinator import CameraCoordinator, clear_login_request, request_captcha
from .presets import delete_preset_options, get_presets, move_to_preset, preset_options
from .preset_selectors import async_refresh_preset_selectors
from .camera_action_selectors import async_apply_camera_power_target_filter, async_restore_camera_power_target_filter

CARD_MODULES = ("iptime-camera-card", "iptime-camera-recovery")


class PreviousCardView(HomeAssistantView):
    """Serve current modules to pages cached by HA's service worker before an update."""

    url = "/iptime_cam/{name}.{version:[0-9a-f]{16}}.js"
    name = "iptime_cam:previous_card"
    requires_auth = False

    async def get(self, request, name, version):
        if name not in CARD_MODULES:
            raise web.HTTPNotFound()
        return web.FileResponse(Path(__file__).parent / "frontend" / f"{name}.js",
                                headers={"Cache-Control": "no-cache"})


async def _async_register_cards(hass):
    frontend = Path(__file__).parent / "frontend"
    # Keep the original manual resource revalidatable. Only cache URLs that
    # change with the source, including the independent recovery module.
    paths = [
        StaticPathConfig(CARD_URL, str(frontend / "iptime-camera-card.js"), False),
        StaticPathConfig("/iptime_cam/icon.png", str(frontend.parent / "brand" / "icon.png"), True),
    ]
    modules = []
    for name in CARD_MODULES:
        path = frontend / f"{name}.js"
        content = await hass.async_add_executor_job(path.read_bytes)
        version = hashlib.sha256(content).hexdigest()[:16]
        url = f"/iptime_cam/{name}.{version}.js"
        paths.append(StaticPathConfig(url, str(path), True))
        modules.append(url)
    await hass.http.async_register_static_paths(paths)
    hass.http.register_view(PreviousCardView)
    for url in modules:
        add_extra_js_url(hass, url)


async def async_setup(hass, config):
    from .websocket import async_register
    from .audio import CameraAudioView
    from .qr import async_setup_qr

    hass.data.setdefault(DOMAIN, {})
    await async_setup_qr(hass)
    await _async_register_cards(hass)
    audio_view = CameraAudioView(hass)
    hass.data[f"{DOMAIN}_audio"] = audio_view
    hass.http.register_view(audio_view)

    async def stop_audio(event):
        await audio_view.close_all()

    hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, stop_audio)
    async_register(hass)
    from .actions import async_register_actions
    async_register_actions(hass)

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

    async def preset_service(call):
        coordinator = hass.data[DOMAIN].get(call.data["entry_id"])
        if coordinator is None or not coordinator.has_ptz:
            raise HomeAssistantError("No loaded PTZ camera with that entry ID")
        try:
            if call.service == "move_to_preset":
                await move_to_preset(coordinator, call.data["preset_id"])
            elif call.service == "delete_preset":
                options = delete_preset_options(coordinator.entry, call.data["preset_id"])
                hass.config_entries.async_update_entry(coordinator.entry, options=options)
            else:
                coords = await coordinator.client.ptz_position() if call.data.get("capture_current") else call.data
                options = preset_options(coordinator.entry, call.data["name"], coords["x"], coords["y"], call.data.get("preset_id"))
                hass.config_entries.async_update_entry(coordinator.entry, options=options)
        except (CameraError, KeyError, ValueError, OSError, TimeoutError) as err:
            raise HomeAssistantError("Camera preset operation failed") from err

    for service in ("move_to_preset", "delete_preset"):
        async_register_admin_service(hass, DOMAIN, service, preset_service, vol.Schema({
            vol.Required("entry_id"): str, vol.Required("preset_id"): str,
        }))
    async_register_admin_service(hass, DOMAIN, "save_preset", preset_service, vol.Schema({
        vol.Required("entry_id"): str, vol.Required("name"): str,
        vol.Optional("preset_id"): str, vol.Optional("capture_current", default=False): bool,
        vol.Inclusive("x", "coordinates"): vol.All(int, vol.Range(min=0, max=355)),
        vol.Inclusive("y", "coordinates"): vol.All(int, vol.Range(min=0, max=90)),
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
    except CaptchaRequired as err:
        request_captcha(hass, entry)
        raise ConfigEntryNotReady("Camera CAPTCHA required") from err
    except AuthenticationError as err:
        raise ConfigEntryAuthFailed("Camera authentication failed") from err
    except (CameraError, OSError, TimeoutError) as err:
        raise ConfigEntryNotReady("Camera is unavailable") from err
    clear_login_request(hass, entry)
    entry.runtime_data = coordinator
    hass.data[DOMAIN][entry.entry_id] = coordinator
    registry = er.async_get(hass)
    expected = {f"{entry.unique_id}_preset_{p['id']}" for p in get_presets(entry)}
    for entity in er.async_entries_for_config_entry(registry, entry.entry_id):
        if entity.unique_id.startswith(f"{entry.unique_id}_preset_") and entity.unique_id not in expected:
            registry.async_remove(entity.entity_id)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    await async_apply_camera_power_target_filter(hass)
    await async_refresh_preset_selectors(hass)
    entry.async_on_unload(entry.add_update_listener(async_reload_entry))
    return True


async def async_reload_entry(hass, entry):
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass, entry):
    if entry.data.get("kind") == "setup_tools":
        return True
    if unloaded := await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        hass.data[DOMAIN].pop(entry.entry_id, None)
        if not hass.data[DOMAIN]:
            await async_restore_camera_power_target_filter(hass)
        await hass.data[f"{DOMAIN}_audio"].close_entry(entry.entry_id)
        await async_refresh_preset_selectors(hass)
    return unloaded
