"""Protocol tests against a synthetic local HTTP server, not real cameras."""
import asyncio
import copy
from email.parser import BytesParser
from email.policy import default
import json
from pathlib import Path

import aiohttp
from aiohttp import web
import pytest
import pytest_asyncio

from custom_components.iptime_cam.client import (
    AuthenticationError, CameraClient, CameraError, CaptchaRequired, MAX_VOICE_BYTES,
)


CONFIG = {
    "STREAM": {"MainResolution": "2", "MainBitrate": "2048", "MainFrame": "25",
               "SubResolution": "1", "SubBitrate": "512", "SubFrame": "15"},
    "OSD": {"DateLoc": "bl", "DateShow": "1", "TitleLoc": "tr", "TitleShow": "0"},
    "IR": {"Vision": "auto", "Sens": "2", "SHour": "20", "SMin": "30", "EHour": "6", "EMin": "10"},
    "VOLUME": {"outvolume": "75", "involume": "0"}, "VIDEOMODE": {"mode": "flip"},
    "VIDEOATTRIBUTE": {"brightness": "50", "contrast": "51", "saturation": "52",
                       "sharpness": "53", "dehaze": "off"},
    "PTZ": {"Startpoint": "1"},
}


@pytest_asyncio.fixture
async def camera_server():
    state = {"logins": 0, "token": None, "requests": [], "writes": [], "voice": [],
             "captcha": False, "bad_login": False, "expired": 0, "ptz": {"Cur_x": "2", "Cur_y": "3"},
             "config": copy.deepcopy(CONFIG), "bad_json": False, "large": False,
             "redirect": None, "error_status": None, "post_body": "ok", "post_status": 200}

    async def get(request):
        state["requests"].append((dict(request.query), request.headers.get("Cookie", "")))
        if request.query.get("tmenu") == "base":
            if state.get("preflight") is not None:
                return state["preflight"]()
            return web.json_response({"SESSION": {"use_captcha": int(state["captcha"])},
                                      "CAMINFO": {"Model": "c200", "Firmware": "1.094"}})
        if state["redirect"]:
            raise web.HTTPFound(state["redirect"])
        if state["error_status"]:
            return web.Response(status=state["error_status"])
        if state["expired"]:
            state["expired"] -= 1
            return web.Response(text="//session_timeout")
        if request.cookies.get("efm_session_id") != state["token"]:
            return web.Response(status=401)
        if state["large"]:
            return web.Response(body=b"x" * (1024 * 1024 + 1))
        if state["bad_json"]:
            return web.Response(text="<html>not json</html>")
        if request.query.get("act") == "ptz":
            return web.json_response({"PTZ": state["ptz"]})
        if request.query.get("tmenu") == "record_event":
            return web.json_response({"SENS": state.get("motion", {"RUN": "0", "EBLOCK": "100,000"})})
        if request.query.get("act") == "config":
            return web.json_response(state["config"])
        return web.json_response({"NETINFO": {"HostName": "test camera", "RTSPPort": "554",
                     "RTSPURL0": "rtsp://192.0.2.20:554/stream_ch00_0"},
                     "HWMAC": {"eth": "none", "wlan": "02:00:00:00:00:01"}})

    async def login(request):
        form = dict(await request.post())
        state["logins"] += 1
        state["last_login"] = form
        if state["bad_login"]:
            return web.Response(text="fail")
        state["token"] = f"session-{state['logins']}"
        response = web.Response(text=state["token"])
        response.set_cookie("efm_session_id", "must-not-share")
        return response

    async def post(request):
        if request.cookies.get("efm_session_id") != state["token"]:
            return web.Response(status=401)
        if state["expired"]:
            state["expired"] -= 1
            return web.Response(text="//session_timeout")
        if request.content_type == "multipart/form-data":
            # Real camera firmware reads the field name from the FIRST header
            # line. aiohttp's normal parser alone accepts incompatible ordering.
            raw = await request.read()
            boundary = request.headers["Content-Type"].split("boundary=", 1)[1].encode()
            chunks = raw.split(b"--" + boundary)[1:-1]
            assert len(chunks) == 4
            for chunk in chunks:
                headers = chunk.lstrip(b"\r\n").split(b"\r\n\r\n", 1)[0]
                assert headers.split(b"\r\n", 1)[0].startswith(b"Content-Disposition: form-data; name=")
                if b'name="VoiceFile"' not in headers:
                    assert b"Content-Type:" not in headers
            message = BytesParser(policy=default).parsebytes(
                b"Content-Type: " + request.headers["Content-Type"].encode() + b"\r\n\r\n" + raw)
            fields = {part.get_param("name", header="content-disposition"): part.get_payload(decode=True)
                      for part in message.iter_parts()}
            state["voice"].append(fields)
        else:
            form = dict(await request.post())
            state["writes"].append(form)
            if form.get("service_name") == "ApplyMdBlock" and not state.get("ignore_motion"):
                state.setdefault("motion", {"RUN": "0", "EBLOCK": "100,000"})["RUN"] = "1" if form["Run"] == "start" else "0"
        return web.Response(text=state["post_body"], status=state["post_status"])

    app = web.Application()
    app.router.add_get("/cgi/iux_get.cgi", get)
    app.router.add_post("/login_handler.cgi", login)

    async def captcha_name(request):
        assert request.query["act"] == "nameonly"
        return web.Response(text=state.get("captcha_name", "a" * 32) + "\n")

    async def captcha_gif(request):
        # The camera serves GIF pixels as a generic binary response.
        return web.Response(body=state.get("captcha_gif", b"GIF89a\xff\x00pixels"),
                            content_type="application/octet-stream")

    app.router.add_get("/captcha.cgi", captcha_name)
    app.router.add_get("/captcha/{name}.gif", captcha_gif)
    app.router.add_post("/cgi/iux_set.cgi", post)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    async with aiohttp.ClientSession(cookie_jar=aiohttp.CookieJar(unsafe=True)) as session:
        client = CameraClient(session, "127.0.0.1", "admin+한글", "p&?=word", http_port=port,
                              rtsp_host="100.64.0.10", rtsp_port=18500)
        yield client, state, session
    await runner.cleanup()


async def test_login_info_and_private_cookie(camera_server):
    client, state, session = camera_server
    # A poisoned shared cookie jar must not replace this camera's session.
    session.cookie_jar.update_cookies({"efm_session_id": "other-camera"})
    info = await client.info()
    assert info["model"] == "c200" and info["firmware"] == "1.094"
    assert info["mac"] == "02:00:00:00:00:01" and info["serial"] is None
    assert state["last_login"] == {"act": "session_id", "captcha_on": "0",
                                   "username": "admin+한글", "passwd": "p&?=word"}
    assert state["logins"] == 1
    assert any(cookie == "efm_session_id=session-1" for _, cookie in state["requests"])
    assert session.cookie_jar.filter_cookies(client._base)["efm_session_id"].value == "other-camera"


async def test_captcha_does_not_send_credentials(camera_server):
    client, state, _ = camera_server
    state["captcha"] = True
    with pytest.raises(CaptchaRequired):
        await client.authenticate()
    assert state["logins"] == 0


async def test_person_reads_captcha_and_it_is_sent_once(camera_server):
    client, state, _ = camera_server
    state["captcha"] = True
    name, image = await client.captcha_image()
    assert (name, image) == ("a" * 32, b"GIF89a\xff\x00pixels")
    assert state["logins"] == 0
    await client.authenticate((name, "typed"))
    assert state["last_login"] == {
        "act": "session_id", "captcha_on": "1", "captcha_file": name, "captcha_code": "typed",
        "username": "admin+한글", "passwd": "p&?=word"}
    assert state["logins"] == 1


async def test_captcha_is_not_sent_after_the_camera_unlocks(camera_server):
    client, state, _ = camera_server
    await client.authenticate(("a" * 32, "typed"))
    assert state["last_login"]["captcha_on"] == "0"
    assert "captcha_code" not in state["last_login"]


@pytest.mark.parametrize("change", [{"captcha_name": "../login"}, {"captcha_name": ""},
                                    {"captcha_gif": b"<html>"}])
async def test_unusable_captcha_is_a_connection_failure(camera_server, change):
    client, state, _ = camera_server
    state.update(change)
    with pytest.raises(CameraError, match="CAPTCHA is unavailable"):
        await client.captcha_image()


async def test_rejected_login(camera_server):
    client, state, _ = camera_server
    state["bad_login"] = True
    with pytest.raises(AuthenticationError):
        await client.authenticate()


@pytest.mark.parametrize("response", [
    lambda: web.Response(status=503), lambda: web.json_response({}),
    lambda: web.json_response({"SESSION": {"use_captcha": "?"}}),
])
async def test_unusable_preflight_is_retryable_and_sends_no_credentials(camera_server, response):
    client, state, _ = camera_server
    state["preflight"] = response
    with pytest.raises(CameraError) as caught:
        await client.authenticate()
    assert not isinstance(caught.value, AuthenticationError)
    assert state["logins"] == 0


async def test_expired_session_refreshes_exactly_once(camera_server):
    client, state, _ = camera_server
    await client.authenticate()
    state["expired"] = 1
    assert await client.ptz_supported()
    assert state["logins"] == 2
    # The camera accepted this account, so a dropped session is not a bad password.
    state["expired"] = 2
    with pytest.raises(CameraError) as caught:
        await client.ptz_supported()
    assert not isinstance(caught.value, AuthenticationError)
    assert state["logins"] == 3
    assert await client.ptz_supported()


async def test_rejected_account_is_not_resent_until_explicit_login(camera_server):
    """Every resend counts toward the camera's three-failure CAPTCHA lockout."""
    client, state, _ = camera_server
    await client.authenticate()
    state.update(token="ended", bad_login=True)
    results = await asyncio.gather(client.info(), client.motion_events(), client.settings(),
                                   return_exceptions=True)
    assert all(isinstance(result, AuthenticationError) for result in results)
    for _ in range(3):
        with pytest.raises(AuthenticationError):
            await client.ptz("left")
    assert state["logins"] == 2
    state["bad_login"] = False
    await client.authenticate()
    assert await client.ptz_supported()


async def test_rejection_log_has_no_credentials_or_body(camera_server, caplog):
    client, state, _ = camera_server
    state["bad_login"] = True
    with pytest.raises(AuthenticationError):
        await client.authenticate()
    assert "HTTP 200" in caplog.text and "4 characters" in caplog.text
    assert "p&?=word" not in caplog.text and "admin" not in caplog.text


@pytest.mark.parametrize("response_body", ["ok", "173:23:ok\n"])
async def test_ptz_and_unsupported_no_write(camera_server, response_body):
    client, state, _ = camera_server
    state["post_body"] = response_body
    await client.ptz("left")
    assert state["writes"][-1] == {"tmenu": "camera", "smenu": "camera_setup",
                                   "service_name": "ApplyPTZ", "Run": "start", "Direction": "left"}
    await client.ptz("center")
    assert state["writes"][-1]["Run"] == "center"
    assert "Direction" not in state["writes"][-1]
    state["ptz"] = "none"
    assert not await client.ptz_supported()
    with pytest.raises(CameraError):
        await client.ptz("right")
    assert len(state["writes"]) == 2
    with pytest.raises(ValueError):
        await client.ptz("stop")  # No guessed stop request.


async def test_center_accepts_calibration_fragment_only_for_center(camera_server):
    client, state, _ = camera_server
    state["post_body"] = ('"PTZ":{"direction":"0","stepcount":"3","Cur_x":"120",'
                          '"Cur_y":"30","Max_x":"355","Max_y":"90",'
                          '"Startpoint":"1","cmove":"yes","pt_init_support":"on",'
                          '"result":"0"},ok')
    await client.ptz("center")
    assert state["writes"][-1]["Run"] == "center"
    with pytest.raises(CameraError):
        await client.ptz("left")
    with pytest.raises(CameraError):
        await client.move_to(120, 30)


@pytest.mark.parametrize("body", [
    '"PTZ":{"Cur_x":"120","Cur_y":"30","cmove":"yes","result":"1"},ok',
    '"PTZ":{"Cur_x":"120","Cur_y":"30","cmove":"no","result":"0"},ok',
    '"PTZ":{"Cur_x":"356","Cur_y":"30","cmove":"yes","result":"0"},ok',
    '"PTZ":{"Cur_x":"120","Cur_y":"91","cmove":"yes","result":"0"},ok',
    '"PTZ":{"Cur_x":true,"Cur_y":"30","cmove":"yes","result":"0"},ok',
    '"PTZ":{"Cur_x":"120","Cur_y":"30","cmove":"yes","result":"0"},fail',
    '"PTZ":{"result":"0"},ok', '"PTZ":null,ok', '"PTZ":broken,ok',
    '"PTZ":{"Cur_x":"120","Cur_y":"30","cmove":"yes","result":"0"},"error":1,ok',
])
async def test_center_rejects_invalid_calibration_ack(camera_server, body):
    client, state, _ = camera_server
    state["post_body"] = body
    with pytest.raises(CameraError):
        await client.ptz("center")


@pytest.mark.parametrize("response_body", ["ok", "173:23:ok"])
async def test_coordinate_move_uses_raw_position_and_reauth(camera_server, response_body):
    client, state, _ = camera_server
    state["post_body"] = response_body
    assert await client.ptz_position() == {"x": 2, "y": 3}
    state["expired"] = 1
    await client.move_to(173, 22)
    assert state["writes"] == [{"tmenu": "camera", "smenu": "camera_setup",
                                "service_name": "ApplyPTZ", "Run": "manual",
                                "Xpoint": "173", "Ypoint": "22"}]
    assert state["logins"] == 2
    state["ptz"] = "none"
    with pytest.raises(CameraError):
        await client.move_to(0, 0)
    assert len(state["writes"]) == 1


@pytest.mark.parametrize("body", ["used:fail", "173:23:fail", "356:23:ok", "173:91:ok", "-1:0:ok", "ok:extra", ""])
async def test_coordinate_move_rejects_invalid_ack(camera_server, body):
    client, state, _ = camera_server
    state["post_body"] = body
    with pytest.raises(CameraError):
        await client.move_to(173, 22)


@pytest.mark.parametrize("x,y", [(-1, 0), (356, 0), (0, -1), (0, 91), (True, 0), (1.5, 0), ("1", 0)])
async def test_invalid_coordinates_are_rejected_before_network(camera_server, x, y):
    client, state, _ = camera_server
    with pytest.raises(ValueError):
        await client.move_to(x, y)
    assert state["logins"] == 0
    assert state["writes"] == []


async def test_voice_multipart_can_be_recreated_after_reauth(camera_server):
    client, state, _ = camera_server
    await client.authenticate()
    state["expired"] = 1
    pcm = b"\x00\x01" * 400
    await client.send_voice(pcm)
    assert state["voice"] == [{"tmenu": b"app", "smenu": b"apply",
                               "service_name": b"ApplyPlayVoice", "VoiceFile": pcm}]
    assert state["logins"] == 2


@pytest.mark.parametrize("status,body", [(200, ""), (200, "fail"), (200, "<html>login</html>"), (500, "")])
async def test_voice_rejects_error_responses(camera_server, status, body):
    client, state, _ = camera_server
    state.update(post_status=status, post_body=body)
    with pytest.raises(CameraError):
        await client.send_voice(bytes(4000))


async def test_empty_ack_is_not_a_settings_or_ptz_success(camera_server):
    client, state, _ = camera_server
    state["post_body"] = ""
    with pytest.raises(CameraError):
        await client.set_settings({"speaker_volume": 5})
    with pytest.raises(CameraError):
        await client.ptz("left")


async def test_c200e_schema_preserves_non_ptz_form(camera_server):
    client, state, _ = camera_server
    state["config"] = json.loads(
        (Path(__file__).parent / "fixtures" / "synthetic-c200e-settings.json").read_text()
    )
    state["ptz"] = "none"
    settings = await client.settings()
    assert settings["speaker_volume"] == 6 and settings["microphone_volume"] == 0
    assert not await client.ptz_supported()
    await client.set_settings({"microphone_volume": 1})
    form = state["writes"][-1]
    assert "Startpoint" not in form
    assert form["involume"] == "55" and form["outvolume"] == "80"
    assert form["IRSens"] == "normal" and form["MainResolution"] == "3"
    assert form["SubResolution"] == "11" and form["dehaze"] == "0"
    assert form["video_mode"] == "normal" and form["DateLoc"] == "tl"


@pytest.mark.parametrize("pcm", [b"", b"x", b"x" * (MAX_VOICE_BYTES + 2)])
async def test_voice_limits_before_io(camera_server, pcm):
    client, state, _ = camera_server
    with pytest.raises(ValueError):
        await client.send_voice(pcm)
    assert state["logins"] == 0 and not state["voice"]


async def test_settings_preserve_full_form(camera_server):
    client, state, _ = camera_server
    before = await client.settings()
    assert before["speaker_volume"] == 5 and before["microphone_volume"] == 0
    await client.set_settings({"microphone_volume": 10, "night_vision": "night"})
    form = state["writes"][-1]
    assert form["involume"] == "100" and form["outvolume"] == "75"
    assert form["Vision"] == "night" and form["IRSens"] == "2"
    assert form["DateShow"] == "on" and form["TitleShow"] == "off"
    assert form["SubBitrate"] == "512" and form["video_mode"] == "flip"
    assert form["brightness"] == "50" and form["Startpoint"] == "1"
    assert form["shour"] == "20" and form["emin"] == "10"
    assert form["service_name"] == "apply" and len(form) == 28


async def test_settings_incomplete_refuses_write(camera_server):
    client, state, _ = camera_server
    del state["config"]["STREAM"]["SubFrame"]
    with pytest.raises(CameraError, match="Incomplete"):
        await client.set_settings({"speaker_volume": 1})
    assert not state["writes"]


@pytest.mark.parametrize("update", [{"speaker_volume": 11}, {"microphone_volume": True},
                                   {"night_vision": "on"}, {"password": "new"}, {}])
async def test_settings_invalid_before_io(camera_server, update):
    client, state, _ = camera_server
    with pytest.raises(ValueError):
        await client.set_settings(update)
    assert not state["requests"]


@pytest.mark.parametrize("flag", ["bad_json", "large"])
async def test_invalid_or_oversized_response(camera_server, flag):
    client, state, _ = camera_server
    state[flag] = True
    with pytest.raises(CameraError):
        await client.info()


async def test_redirect_not_followed(camera_server):
    client, state, _ = camera_server
    state["redirect"] = "http://127.0.0.1:1/should-not-contact"
    with pytest.raises(CameraError, match="302"):
        await client.info()
    assert state["logins"] == 1


async def test_stream_uses_explicit_proxy_not_camera_advertised_address(camera_server):
    client, _, session = camera_server
    await client.info()
    assert client.stream_url() == "rtsp://admin%2B%ED%95%9C%EA%B8%80:p%26%3F%3Dword@100.64.0.10:18500/stream_ch00_0"
    v6 = CameraClient(session, "::1", "u", "p", stream=1)
    assert v6.stream_url() == "rtsp://u:p@[::1]:554/stream_ch00_1"


async def test_two_camera_cookies_do_not_cross(camera_server):
    client, state, session = camera_server
    other = CameraClient(session, "127.0.0.1", "other", "other", http_port=client.http_port)
    await client.authenticate()
    await other.authenticate()
    assert client._token == "session-1" and other._token == "session-2"
    assert not session.cookie_jar.filter_cookies(client._base)
