"""Native provisioning flows and real HA signed-image authentication."""
from dataclasses import replace
import asyncio
import json
from types import SimpleNamespace
from unittest.mock import patch

import pytest

pytest.importorskip("homeassistant")

from aiohttp import web
from homeassistant.components.http import KEY_HASS_USER
from homeassistant.setup import async_setup_component

try:
    from pytest_homeassistant.common import MockConfigEntry
except ModuleNotFoundError:
    from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.iptime_cam.const import DOMAIN
from custom_components.iptime_cam.qr import DATA_QR, QRImageView, QRStore

FIELDS = {"ssid": "Fixture-network", "wifi_password": "wifi-fixture-secret",
          "username": "fixture-owner", "password": "camera-fixture-secret"}


async def open_qr(hass, hass_client, entry=None, *, has_ptz=False):
    # Register HTTP views before the legacy HA test client freezes the router.
    assert await async_setup_component(hass, "config", {})
    assert await async_setup_component(hass, DOMAIN, {})
    if entry is not None:
        entry.add_to_hass(hass)
        hass.data[DOMAIN][entry.entry_id] = SimpleNamespace(has_ptz=has_ptz)
    http = await hass_client()
    base = "/api/config/config_entries/flow" if entry is None else "/api/config/config_entries/options/flow"
    response = await http.post(base, json={"handler": DOMAIN if entry is None else entry.entry_id})
    assert response.status == 200
    menu = await response.json()
    assert "qr" in menu["menu_options"]
    assert "setup_tools" not in menu["menu_options"]
    endpoint = f"{base}/{menu['flow_id']}"
    response = await http.post(endpoint, json={"next_step_id": "qr"})
    assert response.status == 200
    form = await response.json()
    assert form["step_id"] == "qr"
    assert {field["name"] for field in form["data_schema"]} == set(FIELDS)
    return http, endpoint, menu


@pytest.mark.parametrize("finish", ["done", "cancel"])
async def test_qr_signed_image_and_cleanup(hass, hass_client, finish):
    http, endpoint, _ = await open_qr(hass, hass_client)
    response = await http.post(endpoint, json=FIELDS)
    assert response.status == 200
    result = await response.json()
    assert result["step_id"] == "qr_show"
    assert result["last_step"] is True
    for value in FIELDS.values():
        assert value not in json.dumps(result)
    url = result["description_placeholders"]["qr_url"]
    assert "authSig=" in url
    # An HTML/Markdown image does not carry the frontend's bearer header.
    response = await http.get(url, headers={"Authorization": ""})
    assert response.status == 200
    assert response.content_type == "image/svg+xml"
    assert "no-store" in response.headers["Cache-Control"]
    assert "<svg" in await response.text()
    unsigned = url.split("?", 1)[0]
    response = await http.get(unsigned, headers={"Authorization": ""})
    assert response.status == 401
    if finish == "done":
        response = await http.post(endpoint, json={})
        assert (await response.json())["reason"] == "qr_done"
    else:
        response = await http.delete(endpoint)
        assert response.status == 200
    assert not hass.data[DATA_QR].images
    assert not hass.data[DATA_QR]._expiry
    response = await http.get(url, headers={"Authorization": ""})
    assert response.status == 404
    assert not hass.config_entries.async_entries(DOMAIN)


async def test_invalid_qr_does_not_echo_credentials(hass, hass_client):
    http, endpoint, _ = await open_qr(hass, hass_client)
    response = await http.post(endpoint, json={**FIELDS, "ssid": "s" * 33})
    result = await response.json()
    assert result["errors"] == {"base": "invalid_qr"}
    assert result["step_id"] == "qr"
    assert FIELDS["password"] not in json.dumps(result)
    assert FIELDS["wifi_password"] not in json.dumps(result)
    assert DATA_QR not in hass.data or not hass.data[DATA_QR].images
    await http.delete(endpoint)


async def test_image_owner_and_expiration(hass, hass_client):
    http, endpoint, _ = await open_qr(hass, hass_client)
    result = await (await http.post(endpoint, json=FIELDS)).json()
    store = hass.data[DATA_QR]
    token, image = next(iter(store.images.items()))
    view = QRImageView(store)
    for user in (None, SimpleNamespace(id=image.owner_id, is_admin=False),
                 SimpleNamespace(id="another-admin", is_admin=True)):
        with pytest.raises(web.HTTPForbidden):
            await view.get({KEY_HASS_USER: user}, token)
    store.images[token] = replace(image, expires=0)
    response = await http.get(result["description_placeholders"]["qr_url"],
                              headers={"Authorization": ""})
    assert response.status == 404
    assert not store.images
    assert not store._expiry
    await http.delete(endpoint)


@pytest.mark.parametrize("has_ptz", [True, False])
async def test_options_qr_preserves_camera_options(hass, hass_client, has_ptz):
    entry = MockConfigEntry(domain=DOMAIN, title="Fixture camera",
                            data={"host": "192.0.2.10"}, options={"fixture": True})
    http, endpoint, menu = await open_qr(hass, hass_client, entry, has_ptz=has_ptz)
    assert ("presets" in menu["menu_options"]) is has_ptz
    result = await (await http.post(endpoint, json=FIELDS)).json()
    assert result["step_id"] == "qr_show"
    result = await (await http.post(endpoint, json={})).json()
    assert result["reason"] == "qr_done"
    assert dict(entry.options) == {"fixture": True}
    assert len(hass.config_entries.async_entries(DOMAIN)) == 1
    assert not hass.data[DATA_QR].images


async def test_sign_failure_leaves_no_image_or_timer(hass, hass_client):
    http, endpoint, _ = await open_qr(hass, hass_client)
    with patch("custom_components.iptime_cam.qr.async_sign_path", side_effect=ValueError):
        result = await (await http.post(endpoint, json=FIELDS)).json()
    assert result["errors"] == {"base": "invalid_qr"}
    assert not hass.data[DATA_QR].images
    assert not hass.data[DATA_QR]._expiry
    await http.delete(endpoint)


async def test_expiration_removes_pixels_without_another_request(hass):
    store = QRStore(hass)
    with patch("custom_components.iptime_cam.qr.QR_LIFETIME", 0), patch(
        "custom_components.iptime_cam.qr.async_sign_path", return_value="/signed-fixture"
    ):
        store.create("<svg/>", "fixture-admin", "fixture-token")
    await asyncio.sleep(0.01)
    assert not store.images
    assert not store._expiry
