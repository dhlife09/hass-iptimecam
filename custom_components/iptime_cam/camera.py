"""RTSP camera through Home Assistant stream, without a cloud relay."""
import shlex
from homeassistant.components.camera import Camera, CameraEntityFeature
from homeassistant.components.ffmpeg import async_get_image
from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError

from .entity import IpTimeEntity
from .client import CameraError
from .webrtc import WebRTCAudio, without_credentials


async def async_setup_entry(hass, entry, async_add_entities):
    async_add_entities([IpTimeCamera(entry.runtime_data)])


class IpTimeCamera(IpTimeEntity, Camera):
    _attr_supported_features = CameraEntityFeature.STREAM
    _attr_name = None
    _attr_frontend_stream_type = "hls"

    def __init__(self, coordinator):
        Camera.__init__(self)
        IpTimeEntity.__init__(self, coordinator, "camera")
        self.stream_options = {"rtsp_transport": "tcp"}
        self.microphone_enabled = self._read_microphone_enabled()
        self._webrtc_audio = WebRTCAudio(self)
        # Overridden on the instance: HA takes a class override for a native
        # WebRTC camera and would then stop offering the HLS fallback.
        self.async_handle_async_webrtc_offer = self._async_handle_webrtc_offer

    async def _async_handle_webrtc_offer(self, offer_sdp, session_id, send_message):
        await self._webrtc_audio.prepare()
        await Camera.async_handle_async_webrtc_offer(
            self, offer_sdp, session_id, without_credentials(send_message))

    def _read_microphone_enabled(self):
        volume = self.coordinator.data.get("settings", {}).get("microphone_volume")
        return None if volume is None else volume > 0

    @property
    def extra_state_attributes(self):
        return {"connection_error": getattr(self.coordinator, "connection_error", None),
                "motion_detection": self.motion_detection_enabled}

    @property
    def motion_detection_enabled(self):
        return self.coordinator.data.get("motion", {}).get("enabled")

    async def _set_motion_detection(self, enabled):
        try:
            await self.coordinator.client.set_motion_detection(enabled)
        except (CameraError, OSError, TimeoutError) as err:
            raise HomeAssistantError("Could not change camera motion detection") from err
        await self.coordinator.async_request_refresh()

    async def async_enable_motion_detection(self):
        await self._set_motion_detection(True)

    async def async_disable_motion_detection(self):
        await self._set_motion_detection(False)

    @callback
    def _handle_coordinator_update(self):
        enabled = self._read_microphone_enabled()
        if enabled is not None:
            previous = self.microphone_enabled
            self.microphone_enabled = enabled
            if enabled != previous:
                self._webrtc_audio.microphone_changed(enabled)
            if previous is not None and enabled != previous and self.stream is not None:
                # Muted cameras omit the audio track from SDP. Reopen RTSP when
                # that track appears/disappears, including preloaded streams.
                # update_source preserves providers and emits a discontinuity.
                self.stream.update_source(self.coordinator.client.stream_url())
        super()._handle_coordinator_update()

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        self.coordinator.camera_entity = self.entity_id
        self._webrtc_audio.microphone_changed(self.microphone_enabled)

    async def stream_source(self):
        return self.coordinator.client.stream_url()

    async def async_camera_image(self, width=None, height=None):
        return await async_get_image(
            self.hass,
            f"-rtsp_transport tcp -i {shlex.quote(self.coordinator.client.stream_url())}",
            width=width, height=height,
        )
