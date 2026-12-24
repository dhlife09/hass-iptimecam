"""Give Home Assistant's go2rtc an audio source it can play over WebRTC.

HA registers each camera with two sources: the RTSP URL, and an FFmpeg
transcoder that reads the same stream back from go2rtc. The second one never
starts for these cameras, so WebRTC has video only:

- The cameras send AAC as MP4A-LATM. go2rtc 1.9.14 relays that without a media
  type ("m= 0" instead of "m=audio 0"), so FFmpeg finds no audio.
- HA escapes ":" in the stream name as "%3A", and go2rtc then looks up ":".
  Every unique ID here contains one, so the transcoder gets a 404.

The frontend then leaves the playing WebRTC video for the slower HLS stream
because that one has sound, which restarts the picture. Letting FFmpeg read the
audio straight from the camera solves both. Video stays go2rtc's direct copy.
"""
import asyncio
import logging
import re
import time
from dataclasses import replace

from homeassistant.components.camera import WebRTCError
from homeassistant.components.ffmpeg import DATA_FFMPEG

from .audio import stop_process

_LOGGER = logging.getLogger(__name__)
_USERINFO = re.compile(r"://[^/@\s]*@")
# go2rtc holds the video back until the audio source has started, so only a
# camera that delivers audio promptly may use it.
PROBE_TIMEOUT = 4
PROBE_RETRY = 600


def without_credentials(send_message):
    """FFmpeg errors quote the camera URL; viewers must not receive its password."""
    def send(message):
        if isinstance(message, WebRTCError):
            message = replace(message, message=_USERINFO.sub("://***@", message.message))
        send_message(message)
    return send


async def delivers_audio(binary, source):
    """Return whether an audio-only RTSP session produces sound in time.

    Some cameras advertise a track and never send a packet on it.
    """
    try:
        process = await asyncio.create_subprocess_exec(
            binary, "-nostdin", "-hide_banner", "-loglevel", "quiet",
            "-allowed_media_types", "audio", "-rtsp_transport", "tcp", "-i", source,
            "-f", "s16le", "pipe:1",
            stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
    except OSError:
        return False
    try:
        return bool(await asyncio.wait_for(process.stdout.read(1), PROBE_TIMEOUT))
    except TimeoutError:
        return False
    finally:
        await stop_process(process)


class WebRTCAudio:
    """Audio state of one camera entity."""

    def __init__(self, camera):
        self._camera = camera
        self._available = False
        self._task = None
        self._retry_at = 0

    def microphone_changed(self, enabled):
        """The track appears and disappears with the microphone."""
        self._available = False
        self._retry_at = 0
        if self._task is not None:
            self._task.cancel()
            self._task = None
        if enabled is not False:
            self.check()

    def check(self):
        """Test the camera in the background, without delaying a viewer."""
        if self._available or time.monotonic() < self._retry_at or (
            self._task is not None and not self._task.done()
        ):
            return
        manager = self._camera.hass.data.get(DATA_FFMPEG)
        if manager is None:
            return
        self._retry_at = time.monotonic() + PROBE_RETRY
        coordinator = self._camera.coordinator
        self._task = coordinator.entry.async_create_background_task(
            self._camera.hass,
            self._check(manager.binary, coordinator.client.stream_url()),
            "iptime_cam audio check",
        )

    async def _check(self, binary, source):
        self._available = await delivers_audio(binary, source)
        _LOGGER.debug("Direct audio available: %s", self._available)

    async def prepare(self):
        """Replace HA's unusable transcoder before go2rtc answers a viewer."""
        provider = self._camera.webrtc_provider
        if provider is None or provider.domain != "go2rtc":
            return
        if not self._available:
            if self._camera.microphone_enabled is not False:
                self.check()
            return
        try:
            await self._replace_transcoder(provider)
        except Exception as err:  # noqa: BLE001
            # This relies on go2rtc internals. Whatever changes there, the
            # viewer still gets HA's own stream, as before, just without sound.
            _LOGGER.debug("Could not add WebRTC audio: %s", type(err).__name__)

    async def _replace_transcoder(self, provider):
        from homeassistant.components.go2rtc.util import get_camera_identifier

        name = get_camera_identifier(self._camera)
        client = provider._rest_client
        # HA must register the stream itself first. It only recognises (and then
        # keeps) a source that it added, and it applies the orientation setting.
        await provider._update_stream_source(self._camera)
        stream = (await client.streams.list())[name]
        if not any(name in producer.url for producer in stream.producers):
            return  # Already replaced; viewers share this stream.
        source = self._camera.coordinator.client.stream_url()
        # Newer go2rtc versions mask the credentials they report.
        userinfo = _USERINFO.search(source)
        video = stream.producers[0].url
        if userinfo is not None:
            video = video.replace("://***@", userinfo[0])
        await client.streams.add(name, [video, f"ffmpeg:{source}#audio=opus#timeout=3"])
        if name in await client.preload.list():
            await client.preload.enable(name)  # Move it to the replaced stream.
