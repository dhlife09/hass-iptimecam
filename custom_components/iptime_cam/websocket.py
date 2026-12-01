"""Authenticated admin controls; credentials never leave HA for camera operations."""
import base64
import binascii

import voluptuous as vol
from homeassistant.components import websocket_api
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .client import CameraError
from .const import DOMAIN, MAX_VOICE_BYTES
from .discovery import discover, discover_via_bridge, DiscoveryBridgeError
from .onboarding import build_payload, qr_svg


def async_register(hass):
    for handler in (ws_list, ws_ptz, ws_voice, ws_qr, ws_discover):
        websocket_api.async_register_command(hass, handler)


def coordinator_for(hass, entry_id):
    if (coordinator := hass.data[DOMAIN].get(entry_id)) is None:
        raise ValueError("Camera entry is not loaded")
    return coordinator


@websocket_api.websocket_command({vol.Required("type"): "iptime_cam/list"})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_list(hass, connection, msg):
    connection.send_result(msg["id"], {"entries": [
        {"entry_id": entry_id, "title": c.entry.title, "camera_entity": c.camera_entity, "ptz": c.has_ptz}
        for entry_id, c in hass.data[DOMAIN].items()
    ]})


@websocket_api.websocket_command({vol.Required("type"): "iptime_cam/ptz", vol.Required("entry_id"): str, vol.Required("direction"): vol.In(["left", "right", "up", "down", "center"])})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_ptz(hass, connection, msg):
    try:
        coordinator = coordinator_for(hass, msg["entry_id"])
        if not coordinator.has_ptz:
            raise ValueError("This camera does not report PTZ support")
        await coordinator.client.ptz(msg["direction"])
    except (CameraError, ValueError, OSError, TimeoutError):
        connection.send_error(msg["id"], "camera_error", "PTZ command failed")
    else:
        connection.send_result(msg["id"])


@websocket_api.websocket_command({vol.Required("type"): "iptime_cam/voice", vol.Required("entry_id"): str, vol.Required("audio"): vol.All(str, vol.Length(min=4, max=213336))})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_voice(hass, connection, msg):
    try:
        data = base64.b64decode(msg["audio"], validate=True)
        if not data or len(data) > MAX_VOICE_BYTES or len(data) % 2:
            raise ValueError("Invalid PCM length")
        await coordinator_for(hass, msg["entry_id"]).client.send_voice(data)
    except (CameraError, ValueError, binascii.Error, OSError, TimeoutError):
        connection.send_error(msg["id"], "voice_failed", "Voice upload failed; use mono PCM16LE, 8000 Hz, at most 10 seconds")
    else:
        connection.send_result(msg["id"])


@websocket_api.websocket_command({vol.Required("type"): "iptime_cam/qr", vol.Required("ssid"): str, vol.Required("wifi_password"): str, vol.Required("username"): str, vol.Required("password"): str})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_qr(hass, connection, msg):
    try:
        payload, key = build_payload(msg["ssid"], msg["wifi_password"], msg["username"], msg["password"])
        svg = await hass.async_add_executor_job(qr_svg, payload)
    except ValueError as err:
        connection.send_error(msg["id"], "invalid_qr", str(err))
    else:
        connection.send_result(msg["id"], {"svg": svg, "key": key})


@websocket_api.websocket_command({vol.Required("type"): "iptime_cam/discover", vol.Optional("bridge_url"): str, vol.Optional("bridge_token"): str})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_discover(hass, connection, msg):
    try:
        if msg.get("bridge_url"):
            result = await discover_via_bridge(async_get_clientsession(hass), msg["bridge_url"], msg.get("bridge_token", ""))
        else:
            result = await discover()
    except (OSError, ValueError, TimeoutError, DiscoveryBridgeError):
        connection.send_error(msg["id"], "discovery_failed", "LAN discovery failed")
    else:
        connection.send_result(msg["id"], result)
