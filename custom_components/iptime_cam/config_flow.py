"""Local discovery, explicit proxy endpoints, and account configuration."""
import ipaddress
import re

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers import selector

from .client import CameraClient, CameraError, AuthenticationError, CaptchaRequired
from .const import DOMAIN
from .discovery import DiscoveryBridgeError, bridge_endpoint, discover, discover_via_bridge


def host_value(value):
    value = str(value).strip().strip("[]")
    try:
        return str(ipaddress.ip_address(value))
    except ValueError:
        if len(value) > 253 or not re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?", value):
            raise vol.Invalid("Enter a host name or IP, without a URL or port") from None
        return value.rstrip(".").lower()


def connection_schema(defaults=None):
    defaults = defaults or {}
    return vol.Schema({
        # Keep the UI schema serializable; async_step_manual validates hosts.
        vol.Required("host", default=defaults.get("host", "")): str,
        vol.Required("http_port", default=defaults.get("http_port", 80)): vol.All(vol.Coerce(int), vol.Range(min=1, max=65535)),
        vol.Required("username", default=defaults.get("username", "")): str,
        vol.Required("password"): selector.TextSelector(selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)),
        vol.Optional("rtsp_host", default=defaults.get("rtsp_host", defaults.get("host", ""))): str,
        vol.Required("rtsp_port", default=defaults.get("rtsp_port", 554)): vol.All(vol.Coerce(int), vol.Range(min=1, max=65535)),
        vol.Required("stream", default=defaults.get("stream", 0)): vol.In([0, 1]),
    })


class IpTimeConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = 1

    def __init__(self):
        self._defaults = {}
        self._discovered = []
        self._editing = None
        self._bridge_url = ""

    async def async_step_user(self, user_input=None):
        return self.async_show_menu(step_id="user", menu_options=["discover", "bridge", "manual", "setup_tools"])

    async def async_step_setup_tools(self, user_input=None):
        await self.async_set_unique_id("local_setup_tools")
        self._abort_if_unique_id_configured()
        return self.async_create_entry(title="ipTIME local setup tools", data={"kind": "setup_tools"})

    async def async_step_discover(self, user_input=None):
        errors = {}
        self._discovered = []
        try:
            self._discovered = await discover()
        except (OSError, ValueError, TimeoutError):
            errors["base"] = "discovery_failed"
        if not self._discovered:
            return self.async_show_form(step_id="discover", data_schema=vol.Schema({}), errors=errors or {"base": "no_devices"})
        return await self.async_step_select_camera()

    async def async_step_bridge(self, user_input=None):
        """Search the camera LAN via a private authenticated Pi-side helper."""
        errors = {}
        if user_input is not None:
            self._discovered = []
            try:
                self._bridge_url = bridge_endpoint(user_input.get("bridge_url", ""))
                self._discovered = await discover_via_bridge(
                    async_get_clientsession(self.hass), self._bridge_url,
                    user_input.get("bridge_token", ""))
            except ValueError:
                errors["base"] = "invalid_bridge"
            except (DiscoveryBridgeError, OSError, TimeoutError):
                errors["base"] = "discovery_failed"
            else:
                if self._discovered:
                    return await self.async_step_select_camera()
                errors["base"] = "no_devices"
        return self.async_show_form(step_id="bridge", data_schema=vol.Schema({
            vol.Required("bridge_url", default=self._bridge_url): str,
            vol.Required("bridge_token"): selector.TextSelector(
                selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)),
        }), errors=errors)

    async def async_step_select_camera(self, user_input=None):
        errors = {}
        choices = {str(i): f"{item.get('model', 'ipTIME')} — {item['host']}:{item['http_port']}" for i, item in enumerate(self._discovered)}
        if user_input is not None:
            selected = user_input.get("camera")
            if isinstance(selected, str) and selected in choices:
                item = self._discovered[int(selected)]
                self._defaults = {"host": item["host"], "http_port": item["http_port"]}
                return await self.async_step_manual()
            errors["base"] = "invalid_selection"
        if not choices:
            return await self.async_step_user()
        return self.async_show_form(step_id="select_camera", data_schema=vol.Schema({vol.Required("camera"): vol.In(choices)}), errors=errors)

    def _endpoint_already_configured(self, host, port):
        for entry in self._async_current_entries():
            if self._editing and entry.entry_id == self._editing.entry_id:
                continue
            entry_host = entry.data.get("host")
            if entry_host and host_value(entry_host) == host and entry.data.get("http_port", 80) == port:
                return True
        return False

    async def async_step_manual(self, user_input=None):
        errors = {}
        if user_input is not None:
            data = dict(user_input)
            try:
                data["host"] = host_value(data["host"])
                data["rtsp_host"] = host_value(data.get("rtsp_host") or data["host"])
                if self._endpoint_already_configured(data["host"], data.get("http_port", 80)):
                    return self.async_abort(reason="already_configured")
                client = CameraClient(async_get_clientsession(self.hass), **data)
                await client.authenticate()
                info = await client.info()
            except CaptchaRequired:
                errors["base"] = "captcha_required"
            except AuthenticationError:
                errors["base"] = "invalid_auth"
            except (CameraError, OSError, TimeoutError):
                errors["base"] = "cannot_connect"
            except (ValueError, vol.Invalid):
                errors["base"] = "invalid_host"
            else:
                unique = str(info.get("mac") or f"{data['host']}:{data['http_port']}").lower()
                if self._editing:
                    if self._editing.unique_id != unique and info.get("mac"):
                        return self.async_abort(reason="wrong_device")
                    return self.async_update_reload_and_abort(self._editing, data_updates=data)
                await self.async_set_unique_id(unique)
                self._abort_if_unique_id_configured()
                return self.async_create_entry(title=info.get("name") or info.get("model") or data["host"], data=data)
        return self.async_show_form(step_id="manual", data_schema=connection_schema(self._defaults), errors=errors)

    async def async_step_reauth(self, entry_data):
        self._editing = self._get_reauth_entry()
        self._defaults = dict(entry_data)
        return await self.async_step_manual()

    async def async_step_reconfigure(self, user_input=None):
        self._editing = self._get_reconfigure_entry()
        self._defaults = dict(self._editing.data)
        return await self.async_step_manual(user_input)
