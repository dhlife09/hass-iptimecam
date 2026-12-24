"""WebRTC sound for cameras whose audio HA's go2rtc cannot relay."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import pytest

pytest.importorskip("homeassistant")

from homeassistant.components.camera import (
    CameraWebRTCProvider, StreamType, WebRTCAnswer, WebRTCError, async_register_webrtc_provider,
)
from homeassistant.helpers import entity_component

try:
    from pytest_homeassistant.common import MockConfigEntry
except ModuleNotFoundError:
    from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.iptime_cam import webrtc
from custom_components.iptime_cam.const import DOMAIN

SOURCE = "rtsp://owner:fixture%20secret@192.0.2.20:554/stream_ch00_0"
MASKED = SOURCE.replace("owner:fixture%20secret", "***")
DATA = {"host": "192.0.2.20", "http_port": 80, "username": "owner", "password": "fixture secret",
        "rtsp_host": "192.0.2.20", "rtsp_port": 554, "stream": 0}
INFO = {"model": "C200E", "name": "Test camera", "firmware": "1.092"}  # No MAC: host:port is the ID.


class FakeGo2rtc(CameraWebRTCProvider):
    """HA's provider as far as the integration uses it, with an in-memory server."""

    domain = "go2rtc"

    def __init__(self, masked=False, suffix="", preload=False):
        self.masked, self.suffix = masked, suffix
        self.registered = {}
        self.added = []
        self.offered = []
        self.reply = WebRTCAnswer("answer")
        self._rest_client = SimpleNamespace(
            streams=SimpleNamespace(list=self._list, add=self._add),
            preload=SimpleNamespace(list=AsyncMock(side_effect=lambda: self.registered if preload else {}),
                                    enable=AsyncMock()))

    async def _list(self):
        mask = (lambda url: url.replace("owner:fixture%20secret", "***")) if self.masked else str
        return {name: SimpleNamespace(producers=[SimpleNamespace(url=mask(url)) for url in urls])
                for name, urls in self.registered.items()}

    async def _add(self, name, sources):
        self.registered[name] = sources
        self.added.append(sources)

    async def _update_stream_source(self, camera):
        from homeassistant.components.go2rtc.util import get_camera_identifier
        name = get_camera_identifier(camera)
        source = await camera.stream_source() + self.suffix
        if source not in self.registered.get(name, []):
            await self._add(name, [source, f"ffmpeg:{name}#audio=opus#query=log_level=debug"])

    def async_is_supported(self, stream_source):
        return stream_source.startswith("rtsp")

    async def async_handle_async_webrtc_offer(self, camera, offer_sdp, session_id, send_message):
        await self._update_stream_source(camera)
        self.offered.append(next(iter(self.registered.values())))
        send_message(self.reply)

    async def async_on_webrtc_candidate(self, session_id, candidate):
        pass


async def setup_camera(hass, provider, audio, microphone=5):
    entry = MockConfigEntry(domain=DOMAIN, title="Test camera", unique_id="192.0.2.20:80", data=DATA)
    entry.add_to_hass(hass)
    with patch("custom_components.iptime_cam.CameraClient") as factory, patch.object(
        webrtc, "delivers_audio", AsyncMock(return_value=audio)
    ) as probe:
        client = factory.return_value
        client.authenticate = AsyncMock()
        client.info = AsyncMock(return_value=INFO)
        client.ptz_supported = AsyncMock(return_value=False)
        client.settings = AsyncMock(return_value={"microphone_volume": microphone})
        client.motion_settings = AsyncMock(return_value={"enabled": False, "blocks": "1"})
        client.motion_events = AsyncMock(return_value=())
        client.stream_url.return_value = SOURCE
        assert await hass.config_entries.async_setup(entry.entry_id)
        async_register_webrtc_provider(hass, provider)
        await hass.async_block_till_done(wait_background_tasks=True)
    camera_id = hass.states.async_all("camera")[0].entity_id
    camera = hass.data[entity_component.DATA_INSTANCES]["camera"].get_entity(camera_id)
    return camera, probe


async def offer(camera):
    messages = []
    await camera.async_handle_async_webrtc_offer("offer", "session", messages.append)
    return messages


@pytest.mark.parametrize("masked", [False, True])
async def test_viewer_gets_direct_audio_and_the_stream_is_shared(hass, masked):
    provider = FakeGo2rtc(masked=masked)
    camera, probe = await setup_camera(hass, provider, audio=True)
    probe.assert_awaited_once()
    # HLS must stay available where WebRTC cannot connect.
    assert camera.camera_capabilities.frontend_stream_types == {StreamType.HLS, StreamType.WEB_RTC}
    assert await offer(camera) == [WebRTCAnswer("answer")]
    expected = [SOURCE, f"ffmpeg:{SOURCE}#audio=opus#timeout=3"]
    assert provider.offered == [expected]
    changes = len(provider.added)
    await offer(camera)
    assert provider.offered[-1] == expected
    assert len(provider.added) == changes


async def test_orientation_source_and_preload_are_kept(hass):
    suffix = "#video=h264#audio=copy#rotate=180"
    provider = FakeGo2rtc(masked=True, suffix=suffix, preload=True)
    camera, _ = await setup_camera(hass, provider, audio=True)
    await offer(camera)
    assert provider.offered[0][0] == SOURCE + suffix
    provider._rest_client.preload.enable.assert_awaited_once()


@pytest.mark.parametrize("microphone,probes", [(5, 1), (0, 0)])
async def test_camera_without_audio_packets_keeps_ha_stream(hass, microphone, probes):
    provider = FakeGo2rtc()
    camera, probe = await setup_camera(hass, provider, audio=False, microphone=microphone)
    assert probe.await_count == probes
    with patch.object(webrtc, "delivers_audio", AsyncMock()) as again:
        assert await offer(camera) == [WebRTCAnswer("answer")]
        await hass.async_block_till_done(wait_background_tasks=True)
    again.assert_not_called()  # Not once per viewer.
    assert provider.offered[0][0] == SOURCE
    assert provider.offered[0][1].startswith("ffmpeg:iptime_cam_")


async def test_changed_go2rtc_internals_do_not_break_video(hass):
    provider = FakeGo2rtc()
    camera, _ = await setup_camera(hass, provider, audio=True)
    del provider._rest_client
    assert await offer(camera) == [WebRTCAnswer("answer")]


async def test_errors_do_not_show_the_camera_password(hass):
    provider = FakeGo2rtc()
    camera, _ = await setup_camera(hass, provider, audio=True)
    provider.reply = WebRTCError("code", f"Error opening input file {SOURCE}.")
    message, = await offer(camera)
    assert message.message == f"Error opening input file {MASKED}."


async def test_microphone_toggle_repeats_the_check(hass):
    camera, _ = await setup_camera(hass, FakeGo2rtc(), audio=True)
    audio = camera._webrtc_audio
    with patch.object(webrtc, "delivers_audio", AsyncMock(return_value=True)) as probe:
        for volume, available in ((0, False), (5, True)):
            camera.coordinator.data["settings"] = {"microphone_volume": volume}
            camera._handle_coordinator_update()
            await hass.async_block_till_done(wait_background_tasks=True)
            assert audio._available is available
        probe.assert_awaited_once()


@pytest.mark.parametrize("output,expected", [(b"\0", True), (b"", False), (None, False)])
async def test_probe_requires_audio_in_time(output, expected):
    async def read(_):
        return output if output is not None else await asyncio.sleep(60)

    process = SimpleNamespace(stdout=SimpleNamespace(read=read), returncode=0)
    with patch.object(webrtc, "PROBE_TIMEOUT", 0.01), patch.object(
        webrtc.asyncio, "create_subprocess_exec", AsyncMock(return_value=process)
    ) as launch, patch.object(webrtc, "stop_process", AsyncMock()) as stop:
        assert await webrtc.delivers_audio("ffmpeg", SOURCE) is expected
    assert "-allowed_media_types" in launch.call_args.args
    stop.assert_awaited_once_with(process)


async def test_probe_without_ffmpeg():
    with patch.object(webrtc.asyncio, "create_subprocess_exec", Mock(side_effect=FileNotFoundError)):
        assert await webrtc.delivers_audio("ffmpeg", SOURCE) is False
