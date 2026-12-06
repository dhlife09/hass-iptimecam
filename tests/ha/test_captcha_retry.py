from unittest.mock import AsyncMock, patch

import pytest

pytest.importorskip("homeassistant")

from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers.update_coordinator import UpdateFailed
from custom_components.iptime_cam import async_setup_entry
from custom_components.iptime_cam.client import AuthenticationError, CaptchaRequired
from custom_components.iptime_cam.coordinator import CameraCoordinator
from custom_components.iptime_cam.const import DOMAIN
try:
    from pytest_homeassistant.common import MockConfigEntry
except ModuleNotFoundError:
    from pytest_homeassistant_custom_component.common import MockConfigEntry

DATA = {"host": "192.0.2.20", "username": "owner", "password": "fixture"}
INFO = {"model": "C200", "name": "Test camera"}


@pytest.mark.parametrize("error,expected", [
    (CaptchaRequired("fixture"), ConfigEntryNotReady),
    (AuthenticationError("fixture"), ConfigEntryAuthFailed),
])
async def test_setup_captcha_retries_but_wrong_password_requires_attention(hass, error, expected):
    entry = MockConfigEntry(domain=DOMAIN, data=DATA)
    entry.add_to_hass(hass)
    with patch("custom_components.iptime_cam.CameraClient") as factory:
        factory.return_value.authenticate = AsyncMock(side_effect=error)
        with pytest.raises(expected):
            await async_setup_entry(hass, entry)


@pytest.mark.parametrize("stage", ["info", "settings"])
async def test_poll_captcha_is_retryable_and_clears_after_recovery(hass, stage):
    entry = MockConfigEntry(domain=DOMAIN, data=DATA)
    entry.add_to_hass(hass)
    client = AsyncMock()
    client.info.return_value = INFO
    client.settings.return_value = {}
    getattr(client, stage).side_effect = CaptchaRequired("fixture")
    coordinator = CameraCoordinator(hass, entry, client)
    with pytest.raises(UpdateFailed, match="CAPTCHA"):
        await coordinator._async_update_data()
    assert coordinator.connection_error == "captcha_required"
    getattr(client, stage).side_effect = None
    await coordinator._async_update_data()
    assert coordinator.connection_error is None
