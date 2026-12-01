"""On-demand local audio transcoding for cameras whose RTSP audio is G.711.

HA's HLS remuxer drops G.711. This authenticated MP3 stream is independent of
video and only starts FFmpeg while the user listens. No media files are written.
"""
import asyncio
from contextlib import suppress
from dataclasses import dataclass

from aiohttp import web
from homeassistant.components.ffmpeg import DATA_FFMPEG
from homeassistant.components.http import HomeAssistantView, KEY_HASS_USER

from .const import DOMAIN


def ffmpeg_arguments(binary, source):
    return [binary, "-nostdin", "-hide_banner", "-loglevel", "error",
            "-rtsp_transport", "tcp", "-allowed_media_types", "audio",
            "-i", source, "-vn", "-map", "0:a:0",
            "-ac", "1", "-ar", "44100", "-c:a", "libmp3lame", "-b:a", "64k",
            "-f", "mp3", "-flush_packets", "1", "pipe:1"]


async def stop_process(process):
    if process.returncode is None:
        with suppress(ProcessLookupError):
            process.terminate()
        try:
            await asyncio.wait_for(process.wait(), 3)
        except TimeoutError:
            with suppress(ProcessLookupError):
                process.kill()
            await process.wait()


@dataclass
class _Listener:
    """Keep the spawn alive until its child can be reaped, even on disconnect."""

    launch: asyncio.Task
    stopping: bool = False
    cleanup: asyncio.Task | None = None


class CameraAudioView(HomeAssistantView):
    url = "/api/iptime_cam/audio/{entry_id}"
    name = "api:iptime_cam:audio"
    requires_auth = True

    def __init__(self, hass):
        self.hass = hass
        self._active = {}
        self._closing = False

    async def _finish(self, entry_id, listener):
        try:
            # A cancelled HTTP request must not cancel a pending subprocess
            # launch: it may already have created an OS child.
            try:
                process = await listener.launch
            except (OSError, asyncio.CancelledError):
                return
            await stop_process(process)
        finally:
            if self._active.get(entry_id) is listener:
                self._active.pop(entry_id, None)

    async def _close(self, entry_id, listener):
        listener.stopping = True
        if listener.cleanup is None:
            listener.cleanup = asyncio.create_task(self._finish(entry_id, listener))
        await asyncio.shield(listener.cleanup)

    async def close_entry(self, entry_id):
        if (listener := self._active.get(entry_id)) is not None:
            await self._close(entry_id, listener)

    async def close_all(self):
        self._closing = True
        await asyncio.gather(*(self._close(key, listener)
                               for key, listener in list(self._active.items())))

    async def get(self, request, entry_id):
        user = request.get(KEY_HASS_USER)
        if user is None or not user.is_admin:
            raise web.HTTPForbidden()
        if self._closing:
            raise web.HTTPServiceUnavailable()
        coordinator = self.hass.data[DOMAIN].get(entry_id)
        if coordinator is None:
            raise web.HTTPNotFound()
        if entry_id in self._active:
            raise web.HTTPConflict(text="A listener is already connected to this camera")
        manager = self.hass.data.get(DATA_FFMPEG)
        if manager is None:
            raise web.HTTPServiceUnavailable(text="Audio transcoder is unavailable")
        listener = _Listener(asyncio.create_task(asyncio.create_subprocess_exec(
            *ffmpeg_arguments(manager.binary, coordinator.client.stream_url()),
            stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )))
        self._active[entry_id] = listener
        response = None
        try:
            process = await asyncio.shield(listener.launch)
            if listener.stopping:
                raise web.HTTPServiceUnavailable()
            # Don't send HTTP 200 until there is audio. Broken RTSP/no audio is 502.
            first = await asyncio.wait_for(process.stdout.read(4096), 20)
            if not first:
                raise web.HTTPBadGateway(text="Camera audio could not be opened")
            response = web.StreamResponse(headers={
                "Content-Type": "audio/mpeg", "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
            })
            await response.prepare(request)
            await response.write(first)
            async with asyncio.timeout(1800):
                while chunk := await asyncio.wait_for(process.stdout.read(4096), 20):
                    await response.write(chunk)
            return response
        except (OSError, TimeoutError):
            if response is not None and response.prepared:
                # Headers are already sent; a second 502 response is invalid.
                # This includes ConnectionResetError from a disconnected player.
                response.force_close()
                return response
            raise web.HTTPBadGateway(text="Camera audio stream is unavailable") from None
        finally:
            await self._close(entry_id, listener)
