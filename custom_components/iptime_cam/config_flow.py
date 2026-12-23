"""Local discovery, explicit proxy endpoints, and account configuration."""
import ipaddress
import re

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers import selector

from .client import CameraClient, CameraError, AuthenticationError, CaptchaRequired
from .const import DOMAIN
from .discovery import DiscoveryBridgeError, bridge_endpoint, discover, discover_via_bridge
from .onboarding import build_payload, qr_svg
from .qr import DATA_QR, async_setup_qr, qr_request_owner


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


class QRFlowMixin:
    """Native QR form shared by initial setup and existing-camera options."""

    @callback
    def _clear_qr(self):
        self._qr_generation = getattr(self, "_qr_generation", 0) + 1
        if token := getattr(self, "_qr_token", None):
            if store := self.hass.data.get(DATA_QR):
                store.revoke(token)
        self._qr_token = None
        self._qr_url = None
        self._qr_key = None

    @callback
    def async_remove(self):
        self._clear_qr()
        super().async_remove()

    async def async_step_qr(self, user_input=None):
        self._clear_qr()
        errors = {}
        if user_input is not None:
            if (owner := qr_request_owner()) is None:
                return self.async_abort(reason="qr_requires_ui")
            try:
                generation = self._qr_generation
                payload, key = build_payload(**user_input)
                svg = await self.hass.async_add_executor_job(qr_svg, payload)
                if generation != self._qr_generation:
                    return self.async_abort(reason="qr_done")
                store = await async_setup_qr(self.hass)
                self._qr_token, self._qr_url = store.create(svg, *owner)
            except ValueError:
                errors["base"] = "invalid_qr"
            else:
                self._qr_key = key
                return await self.async_step_qr_show()
        return self.async_show_form(step_id="qr", data_schema=vol.Schema({
            vol.Required("ssid"): str,
            vol.Required("wifi_password"): selector.TextSelector(
                selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)),
            vol.Required("username"): str,
            vol.Required("password"): selector.TextSelector(
                selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)),
        }), errors=errors)

    async def async_step_qr_show(self, user_input=None):
        if user_input is not None:
            self._clear_qr()
            return self.async_abort(reason="qr_done")
        store = self.hass.data.get(DATA_QR)
        if store is None or getattr(self, "_qr_token", None) not in store.images:
            self._clear_qr()
            return self.async_abort(reason="qr_expired")
        return self.async_show_form(step_id="qr_show", data_schema=vol.Schema({}),
                                   description_placeholders={"qr_url": self._qr_url,
                                                             "matching_key": self._qr_key},
                                   last_step=True)


class IpTimeConfigFlow(QRFlowMixin, config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = 1

    def __init__(self):
        self._defaults = {}
        self._discovered = []
        self._editing = None
        self._bridge_url = ""
        self._pending = None
        self._captcha_name = None

    async def async_step_user(self, user_input=None):
        return self.async_show_menu(step_id="user", menu_options=["discover", "bridge", "manual", "qr"])

    async def async_step_setup_tools(self, user_input=None):
        # Compatibility for a setup menu already open during an upgrade.
        return await self.async_step_qr(user_input)

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        return IpTimeOptionsFlow()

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
        """Search the camera LAN via an authenticated discovery helper."""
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
        if user_input is None:
            return self._show_manual()
        data = dict(user_input)
        try:
            data["host"] = host_value(data["host"])
            data["rtsp_host"] = host_value(data.get("rtsp_host") or data["host"])
        except (ValueError, vol.Invalid):
            return self._show_manual("invalid_host")
        if self._endpoint_already_configured(data["host"], data.get("http_port", 80)):
            return self.async_abort(reason="already_configured")
        self._defaults = data
        result, error = await self._async_connect(data)
        if error == "captcha_required":
            self._pending = data
            return await self.async_step_captcha()
        return result or self._show_manual(error)

    @callback
    def _show_manual(self, error=None):
        return self.async_show_form(step_id="manual", data_schema=connection_schema(self._defaults),
                                    errors={"base": error} if error else {})

    async def _async_connect(self, data, captcha=None):
        """Log in once and save the camera, returning a result or an error key."""
        try:
            client = CameraClient(async_get_clientsession(self.hass), **data)
            await client.authenticate(*([captcha] if captcha else []))
            info = await client.info()
        except CaptchaRequired:
            return None, "captcha_required"
        except AuthenticationError:
            return None, "invalid_auth"
        except (CameraError, OSError, TimeoutError):
            return None, "cannot_connect"
        except ValueError:
            return None, "invalid_host"
        unique = str(info.get("mac") or f"{data['host']}:{data['http_port']}").lower()
        if self._editing:
            if self._editing.unique_id != unique and info.get("mac"):
                return self.async_abort(reason="wrong_device"), None
            return self._save_and_reload(data), None
        await self.async_set_unique_id(unique)
        self._abort_if_unique_id_configured()
        return self.async_create_entry(
            title=info.get("name") or info.get("model") or data["host"], data=data), None

    @callback
    def _save_and_reload(self, data):
        entry = self._editing
        changed = self.hass.config_entries.async_update_entry(entry, data={**entry.data, **data})
        # A loaded entry's own update listener already reloads it after a change.
        if not (changed and entry.update_listeners):
            self.hass.config_entries.async_schedule_reload(entry.entry_id)
        return self.async_abort(reason="reconfigure_successful"
                                if self.source == config_entries.SOURCE_RECONFIGURE
                                else "reauth_successful")

    async def async_step_captcha(self, user_input=None):
        """Show the camera's own CAPTCHA and submit what the person typed, once."""
        if self._pending is None:
            return self._show_manual()
        code = (user_input or {}).get("code", "").strip()
        if code and self._captcha_name:
            name, self._captcha_name = self._captcha_name, None
            self._clear_qr()
            result, error = await self._async_connect(self._pending, (name, code))
            if result:
                return result
            # The camera does not say whether the text or the account was wrong.
            self._pending = None
            return self._show_manual("captcha_rejected" if error in {
                "invalid_auth", "captcha_required"} else error)
        self._clear_qr()
        self._captcha_name = None
        url = ""
        # HA opens login prompts in the background. Fetch the short-lived image
        # only when an administrator actually views the form.
        if (owner := qr_request_owner()) is not None:
            try:
                client = CameraClient(async_get_clientsession(self.hass), **self._pending)
                name, image = await client.captcha_image()
                store = await async_setup_qr(self.hass)
                self._qr_token, url = store.create(image, *owner, content_type="image/gif")
            except (CameraError, ValueError, OSError, TimeoutError):
                self._pending = None
                return self._show_manual("captcha_required")
            self._captcha_name = name
        return self.async_show_form(
            step_id="captcha", data_schema=vol.Schema({vol.Optional("code", default=""): str}),
            description_placeholders={"captcha_url": url})

    async def async_step_reauth(self, entry_data):
        self._editing = self._get_reauth_entry()
        data = dict(entry_data)
        captcha = data.pop("captcha", False)
        self._defaults = data
        if captcha:
            self._pending = data
            return await self.async_step_captcha()
        return self._show_manual()

    async def async_step_reconfigure(self, user_input=None):
        self._editing = self._get_reconfigure_entry()
        self._defaults = dict(self._editing.data)
        return await self.async_step_manual(user_input)


class IpTimeOptionsFlow(QRFlowMixin, config_entries.OptionsFlow):
    """Camera management and optical provisioning inside HA Settings."""

    async def async_step_init(self, user_input=None):
        coordinator = self.hass.data.get(DOMAIN, {}).get(self.config_entry.entry_id)
        menus = ["qr"]
        if getattr(coordinator, "has_ptz", False) or self.config_entry.options.get("presets"):
            menus.insert(0, "presets")
        return self.async_show_menu(step_id="init", menu_options=menus)

    async def async_step_presets(self, user_input=None):
        from .presets_flow import async_step_presets
        return await async_step_presets(self, user_input)
