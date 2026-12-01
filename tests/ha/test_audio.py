"""Authenticated HA audio HTTP endpoint; no camera or real FFmpeg is contacted."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

pytest.importorskip("homeassistant")

from aiohttp import web
from aiohttp.test_utils import make_mocked_request
from homeassistant.components.ffmpeg import DATA_FFMPEG
from homeassistant.components.http import KEY_HASS_USER
from homeassistant.setup import async_setup_component

from custom_components.iptime_cam.audio import CameraAudioView, ffmpeg_arguments
from custom_components.iptime_cam.const import DOMAIN


ENTRY = "camera-entry"
URL = f"/api/iptime_cam/audio/{ENTRY}"
SOURCE = "rtsp://owner:fixture-secret@192.0.2.20:554/stream_ch00_0"


class Process:
    """A pipe that stops on terminate, matching subprocess EOF behavior."""

    def __init__(self, initial=b"", eof=False):
        self.stdout = asyncio.StreamReader()
        self.returncode = None
        self.terminated = 0
        self.killed = 0
        self.exited = asyncio.Event()
        if initial:
            self.stdout.feed_data(initial)
        if eof:
            self.stdout.feed_eof()

    def terminate(self):
        self.terminated += 1
        self.returncode = -15
        self.stdout.feed_eof()
        self.exited.set()

    def kill(self):
        self.killed += 1
        self.returncode = -9
        self.stdout.feed_eof()
        self.exited.set()

    async def wait(self):
        await self.exited.wait()
        return self.returncode


@pytest.fixture
async def view(hass):
    assert await async_setup_component(hass, "http", {})
    hass.data[DOMAIN] = {ENTRY: SimpleNamespace(client=SimpleNamespace(stream_url=lambda: SOURCE))}
    hass.data[DATA_FFMPEG] = SimpleNamespace(binary="fixture-ffmpeg")
    result = CameraAudioView(hass)
    hass.http.register_view(result)
    return result


@pytest.fixture
async def client(hass_client, view):
    return await hass_client()


def admin_request():
    request = make_mocked_request("GET", URL)
    request[KEY_HASS_USER] = SimpleNamespace(is_admin=True)
    return request


async def test_http_requires_valid_token_before_launch(client):
    with patch("custom_components.iptime_cam.audio.asyncio.create_subprocess_exec", new_callable=AsyncMock) as spawn:
        response = await client.get(URL, headers={"Authorization": "Bearer invalid-fixture-token"})
    assert response.status == 401
    spawn.assert_not_awaited()


async def test_http_non_admin_cannot_launch(client, hass_admin_user):
    hass_admin_user.is_owner = False
    hass_admin_user.groups = []
    with patch("custom_components.iptime_cam.audio.asyncio.create_subprocess_exec", new_callable=AsyncMock) as spawn:
        response = await client.get(URL)
    assert response.status == 403
    spawn.assert_not_awaited()


async def test_http_unknown_entry_cannot_launch(client):
    with patch("custom_components.iptime_cam.audio.asyncio.create_subprocess_exec", new_callable=AsyncMock) as spawn:
        response = await client.get("/api/iptime_cam/audio/missing")
    assert response.status == 404
    spawn.assert_not_awaited()


async def test_http_eof_reaps_child_and_does_not_write_media_files(client, view):
    process = Process(b"fixture-mp3-data", eof=True)
    with patch("custom_components.iptime_cam.audio.asyncio.create_subprocess_exec", new_callable=AsyncMock, return_value=process) as spawn:
        response = await client.get(URL)
        assert response.status == 200
        assert response.headers["Content-Type"] == "audio/mpeg"
        assert response.headers["Cache-Control"] == "no-store"
        assert await response.read() == b"fixture-mp3-data"
    assert not view._active
    assert process.terminated == 1
    args = spawn.await_args.args
    assert args == tuple(ffmpeg_arguments("fixture-ffmpeg", SOURCE))
    assert args[-1] == "pipe:1"
    assert args[args.index("-rtsp_transport") + 1] == "tcp"
    assert "-vn" in args


async def test_http_no_audio_is_502_before_headers_and_reaps_child(client, view):
    process = Process(eof=True)
    with patch("custom_components.iptime_cam.audio.asyncio.create_subprocess_exec", new_callable=AsyncMock, return_value=process):
        response = await client.get(URL)
        assert response.status == 502
        assert "fixture-secret" not in await response.text()
    assert process.terminated == 1
    assert not view._active


async def test_http_failed_spawn_is_sanitized_and_releases_slot(client, view):
    with patch("custom_components.iptime_cam.audio.asyncio.create_subprocess_exec", new_callable=AsyncMock, side_effect=OSError(SOURCE)):
        response = await client.get(URL)
        assert response.status == 502
        assert "fixture-secret" not in await response.text()
    assert not view._active


async def test_http_one_listener_and_unload_cleanup(client, view, hass):
    process = Process(b"first")
    with patch("custom_components.iptime_cam.audio.asyncio.create_subprocess_exec", new_callable=AsyncMock, return_value=process) as spawn:
        response = await client.get(URL)
        assert await response.content.readexactly(5) == b"first"
        conflict = await client.get(URL)
        assert conflict.status == 409
        spawn.assert_awaited_once()
        hass.data[DOMAIN].pop(ENTRY)
        await view.close_entry(ENTRY)
        await response.read()
    assert process.terminated == 1
    assert not view._active


async def test_http_unload_during_spawn_waits_then_reaps_child(client, view, hass):
    entered, release = asyncio.Event(), asyncio.Event()
    process = Process(b"should-never-be-played")

    async def launch(*args, **kwargs):
        entered.set()
        await release.wait()
        return process

    with patch("custom_components.iptime_cam.audio.asyncio.create_subprocess_exec", side_effect=launch):
        pending = asyncio.create_task(client.get(URL))
        await entered.wait()
        hass.data[DOMAIN].pop(ENTRY)
        closing = asyncio.create_task(view.close_entry(ENTRY))
        await asyncio.sleep(0)
        assert not closing.done()
        release.set()
        await closing
        response = await pending
        assert response.status == 503
    assert process.terminated == 1
    assert not view._active


async def test_cancelled_request_during_spawn_cannot_orphan_child(view):
    entered, release = asyncio.Event(), asyncio.Event()
    process = Process()

    async def launch(*args, **kwargs):
        entered.set()
        await release.wait()
        return process

    with patch("custom_components.iptime_cam.audio.asyncio.create_subprocess_exec", side_effect=launch):
        task = asyncio.create_task(view.get(admin_request(), ENTRY))
        await entered.wait()
        task.cancel()
        await asyncio.sleep(0)
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert process.terminated == 1
    assert not view._active


async def test_disconnected_writer_reaps_child_without_second_http_response(view):
    process = Process(b"first")
    response = SimpleNamespace(prepared=True, prepare=AsyncMock(),
                               write=AsyncMock(side_effect=ConnectionResetError()),
                               force_close=lambda: None)
    with patch("custom_components.iptime_cam.audio.asyncio.create_subprocess_exec", new_callable=AsyncMock, return_value=process), \
         patch("custom_components.iptime_cam.audio.web.StreamResponse", return_value=response):
        assert await view.get(admin_request(), ENTRY) is response
    assert process.terminated == 1
    assert not view._active


async def test_http_shutdown_reaps_and_rejects_new_listener(client, view):
    process = Process(b"first")
    with patch("custom_components.iptime_cam.audio.asyncio.create_subprocess_exec", new_callable=AsyncMock, return_value=process) as spawn:
        response = await client.get(URL)
        assert response.status == 200
        await view.close_all()
        await response.read()
        unavailable = await client.get(URL)
        assert unavailable.status == 503
        spawn.assert_awaited_once()
    assert process.terminated == 1
    assert not view._active


async def test_no_admin_in_direct_request_never_launches(view):
    with patch("custom_components.iptime_cam.audio.asyncio.create_subprocess_exec", new_callable=AsyncMock) as spawn:
        with pytest.raises(web.HTTPForbidden):
            await view.get(make_mocked_request("GET", URL), ENTRY)
    spawn.assert_not_awaited()
