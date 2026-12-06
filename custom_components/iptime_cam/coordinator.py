"""Poll only local camera metadata; video is handled by HA stream."""
from datetime import timedelta
import logging

from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .client import AuthenticationError, CameraError, CaptchaRequired
from .const import DOMAIN

LOGGER = logging.getLogger(__name__)


class CameraCoordinator(DataUpdateCoordinator):
    def __init__(self, hass, entry, client):
        super().__init__(hass, LOGGER, name=DOMAIN, update_interval=timedelta(seconds=60), config_entry=entry)
        self.client = client
        self.entry = entry
        self.has_ptz = False
        self.camera_entity = None
        self.connection_error = None

    async def _async_update_data(self):
        try:
            info = await self.client.info()
            try:
                settings = await self.client.settings()
            except AuthenticationError:
                raise
            except (CameraError, ValueError):
                settings = {}
            try:
                motion = await self.client.motion_settings()
            except AuthenticationError:
                raise
            except (CameraError, ValueError):
                motion = {}
            self.connection_error = None
            return {"info": info, "settings": settings, "motion": motion}
        except CaptchaRequired as err:
            self.connection_error = "captcha_required"
            raise UpdateFailed("Camera CAPTCHA required") from err
        except AuthenticationError as err:
            self.connection_error = "invalid_auth"
            raise ConfigEntryAuthFailed("Camera login requires attention") from err
        except (CameraError, OSError, TimeoutError) as err:
            self.connection_error = "cannot_connect"
            raise UpdateFailed("Camera is unavailable") from err
