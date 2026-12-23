"""Short-lived, owner-bound QR and CAPTCHA images for native HA setup flows."""
from dataclasses import dataclass
from datetime import timedelta
import secrets
import time

from aiohttp import web
from homeassistant.components import websocket_api
from homeassistant.components.http import (
    HomeAssistantView,
    KEY_HASS_REFRESH_TOKEN_ID,
    KEY_HASS_USER,
)
from homeassistant.components.http.auth import async_sign_path
from homeassistant.const import EVENT_HOMEASSISTANT_STOP
from homeassistant.core import callback
from homeassistant.helpers.http import current_request

DATA_QR = "iptime_cam_qr"
QR_LIFETIME = 300
MAX_ACTIVE_QR = 16


@dataclass(frozen=True)
class _Image:
    body: bytes
    owner_id: str
    expires: float
    content_type: str = "image/svg+xml"


class QRStore:
    """Keep QR pixels in RAM only; never persist provisioning credentials."""

    def __init__(self, hass):
        self.hass = hass
        self.images: dict[str, _Image] = {}
        self._expiry = {}

    @callback
    def create(self, image: str | bytes, owner_id: str, refresh_token_id: str,
               content_type: str = "image/svg+xml") -> tuple[str, str]:
        if len(self.images) >= MAX_ACTIVE_QR:
            raise ValueError("Too many active provisioning codes")
        token = secrets.token_urlsafe(32)
        self.images[token] = _Image(
            image.encode("utf-8") if isinstance(image, str) else image,
            owner_id, time.monotonic() + QR_LIFETIME, content_type)
        self._expiry[token] = self.hass.loop.call_later(QR_LIFETIME, self.revoke, token)
        path = f"/api/iptime_cam/qr/{token}{'.gif' if content_type == 'image/gif' else '.svg'}"
        try:
            signed = async_sign_path(self.hass, path, timedelta(seconds=QR_LIFETIME),
                                     refresh_token_id=refresh_token_id)
        except Exception:
            self.revoke(token)
            raise
        return token, signed

    @callback
    def revoke(self, token):
        self.images.pop(token, None)
        if timer := self._expiry.pop(token, None):
            timer.cancel()

    @callback
    def close(self, _event=None):
        for token in list(self.images):
            self.revoke(token)


class QRImageView(HomeAssistantView):
    url = "/api/iptime_cam/qr/{token}.svg"
    extra_urls = ["/api/iptime_cam/qr/{token}.gif"]
    name = "api:iptime_cam:qr"
    requires_auth = True

    def __init__(self, store):
        self.store = store

    async def get(self, request, token):
        user = request.get(KEY_HASS_USER)
        if user is None or not user.is_admin:
            raise web.HTTPForbidden()
        image = self.store.images.get(token)
        if image is None:
            raise web.HTTPNotFound()
        if time.monotonic() >= image.expires:
            self.store.revoke(token)
            raise web.HTTPNotFound()
        if user.id != image.owner_id:
            raise web.HTTPForbidden()
        return web.Response(body=image.body, content_type=image.content_type, headers={
            "Cache-Control": "no-store, private, max-age=0",
            "Pragma": "no-cache",
            "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "no-referrer",
            "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; sandbox",
        })


async def async_setup_qr(hass):
    """Register the view once, including when setup starts without a camera."""
    if DATA_QR not in hass.data:
        store = QRStore(hass)
        hass.data[DATA_QR] = store
        hass.http.register_view(QRImageView(store))
        hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, store.close)
    return hass.data[DATA_QR]


@callback
def qr_request_owner():
    """Bind the rendered URL to the actual admin who opened the HA form."""
    request = current_request.get()
    if request is not None:
        user = request.get(KEY_HASS_USER)
        refresh_token_id = request.get(KEY_HASS_REFRESH_TOKEN_ID)
    elif connection := websocket_api.current_connection.get():
        user = connection.user
        refresh_token_id = connection.refresh_token_id
    else:
        return None
    if user is None or not user.is_admin or not refresh_token_id:
        return None
    return user.id, refresh_token_id
