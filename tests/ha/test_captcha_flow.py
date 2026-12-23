"""A person enters the camera's CAPTCHA in HA's own login prompt."""
import json
from unittest.mock import AsyncMock, patch

import pytest

pytest.importorskip("homeassistant")

from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntryState
from homeassistant.setup import async_setup_component

try:
    from pytest_homeassistant.common import MockConfigEntry
except ModuleNotFoundError:
    from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.iptime_cam.client import AuthenticationError, CameraError, CaptchaRequired
from custom_components.iptime_cam.const import DOMAIN
from custom_components.iptime_cam.coordinator import CameraCoordinator
from custom_components.iptime_cam.qr import DATA_QR

DATA = {"host": "192.0.2.20", "http_port": 80, "username": "fixture-owner",
        "password": "fixture-secret", "rtsp_host": "192.0.2.20", "rtsp_port": 554, "stream": 0}
INFO = {"model": "C200", "name": "Test camera", "mac": "02:00:00:00:00:01"}
GIF = b"GIF89a\xff\x00pixels"
FLOW = "/api/config/config_entries/flow"
CLIENT = "custom_components.iptime_cam.config_flow.CameraClient"
SETUP = "custom_components.iptime_cam.async_setup_entry"


def flows(hass):
    return hass.config_entries.flow.async_progress_by_handler(DOMAIN)


async def locked_entry(hass, hass_client):
    """Set up a saved camera whose login is locked, as after an HA restart."""
    assert await async_setup_component(hass, "config", {})
    assert await async_setup_component(hass, DOMAIN, {})
    http = await hass_client()
    entry = MockConfigEntry(domain=DOMAIN, title="C200", unique_id=INFO["mac"], data=DATA)
    entry.add_to_hass(hass)
    with patch("custom_components.iptime_cam.CameraClient") as factory:
        factory.return_value.authenticate = AsyncMock(side_effect=CaptchaRequired("fixture"))
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.SETUP_RETRY
    flow, = flows(hass)
    assert flow["context"]["source"] == SOURCE_REAUTH
    assert flow["step_id"] == "captcha"
    return http, entry, f"{FLOW}/{flow['flow_id']}"


def camera(factory, **login):
    client = factory.return_value
    client.captcha_image = AsyncMock(return_value=("a" * 32, GIF))
    client.authenticate = AsyncMock(**login)
    client.info = AsyncMock(return_value=INFO)
    return client


async def test_saved_account_logs_in_with_typed_captcha(hass, hass_client):
    http, entry, endpoint = await locked_entry(hass, hass_client)
    with patch(CLIENT) as factory, patch(SETUP, return_value=True):
        client = camera(factory)
        form = await (await http.get(endpoint)).json()
        assert form["step_id"] == "captcha"
        assert DATA["password"] not in json.dumps(form)
        url = form["description_placeholders"]["captcha_url"]
        image = await http.get(url, headers={"Authorization": ""})
        assert image.status == 200
        assert image.content_type == "image/gif"
        assert await image.read() == GIF
        unsigned = await http.get(url.split("?", 1)[0], headers={"Authorization": ""})
        assert unsigned.status == 401
        client.authenticate.assert_not_awaited()

        # An empty submission only asks for another image.
        form = await (await http.post(endpoint, json={"code": ""})).json()
        assert form["step_id"] == "captcha"
        assert form["description_placeholders"]["captcha_url"] != url
        client.authenticate.assert_not_awaited()
        assert len(hass.data[DATA_QR].images) == 1

        result = await (await http.post(endpoint, json={"code": " typed "})).json()
        await hass.async_block_till_done()
    assert result["reason"] == "reauth_successful"
    client.authenticate.assert_awaited_once_with(("a" * 32, "typed"))
    assert entry.data == DATA
    assert entry.state is ConfigEntryState.LOADED
    assert not hass.data[DATA_QR].images
    assert not flows(hass)


async def test_rejection_returns_to_account_form_without_resending(hass, hass_client):
    http, _, endpoint = await locked_entry(hass, hass_client)
    with patch(CLIENT) as factory:
        client = camera(factory, side_effect=AuthenticationError("fixture"))
        await http.get(endpoint)
        form = await (await http.post(endpoint, json={"code": "typed"})).json()
        assert form["step_id"] == "manual"
        assert form["errors"] == {"base": "captcha_rejected"}
        assert DATA["password"] not in json.dumps(form)
        assert client.authenticate.await_count == 1
        # The corrected account is preflighted first and gets a new image.
        client.authenticate.side_effect = CaptchaRequired("fixture")
        form = await (await http.post(endpoint, json=DATA)).json()
        assert form["step_id"] == "captcha"
        assert form["description_placeholders"]["captcha_url"]
        await http.delete(endpoint)
    assert not hass.data[DATA_QR].images


async def test_unavailable_image_falls_back_to_web_instructions(hass, hass_client):
    http, _, endpoint = await locked_entry(hass, hass_client)
    with patch(CLIENT) as factory:
        camera(factory).captcha_image.side_effect = CameraError("fixture")
        form = await (await http.get(endpoint)).json()
    assert form["step_id"] == "manual"
    assert form["errors"] == {"base": "captcha_required"}


async def test_prompt_is_removed_when_polling_recovers(hass):
    entry = MockConfigEntry(domain=DOMAIN, title="C200", unique_id=INFO["mac"], data=DATA)
    entry.add_to_hass(hass)
    client = AsyncMock()
    client.info.side_effect = CaptchaRequired("fixture")
    client.settings.return_value = {}
    coordinator = CameraCoordinator(hass, entry, client)
    for _ in range(2):
        await coordinator.async_refresh()
        await hass.async_block_till_done()
        assert len(flows(hass)) == 1
    client.info.side_effect = None
    client.info.return_value = INFO
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert not flows(hass)


@pytest.mark.parametrize("change,reloads", [({}, 1), ({"password": "changed"}, 1)])
async def test_reconfigure_of_a_loaded_camera_reloads_once(hass, change, reloads):
    from custom_components.iptime_cam import async_reload_entry

    async def setup(hass, entry):
        entry.async_on_unload(entry.add_update_listener(async_reload_entry))
        return True

    entry = MockConfigEntry(domain=DOMAIN, title="C200", unique_id=INFO["mac"], data=DATA)
    entry.add_to_hass(hass)
    with patch(CLIENT) as factory, patch(SETUP, side_effect=setup) as setup_entry, patch(
        "custom_components.iptime_cam.async_unload_entry", return_value=True
    ):
        camera(factory)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        setup_entry.reset_mock()
        flow = await entry.start_reconfigure_flow(hass)
        result = await hass.config_entries.flow.async_configure(flow["flow_id"], {**DATA, **change})
        await hass.async_block_till_done()
        assert result["reason"] == "reconfigure_successful"
        assert setup_entry.call_count == reloads
    assert entry.data == {**DATA, **change}
