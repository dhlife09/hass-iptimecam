"""Local CGI client reconstructed from ipTIME CAM 1.78 and firmware 1.094.

No cloud discovery, DDNS registration, UPnP, or firmware modification is used.
"""
from __future__ import annotations

import asyncio
from datetime import datetime
import ipaddress
import json
import logging
import re
from typing import Any
from urllib.parse import quote

import aiohttp
from yarl import URL

LOGGER = logging.getLogger(__name__)


class CameraError(Exception):
    """Camera transport or protocol failure; messages contain no payloads."""


class AuthenticationError(CameraError):
    """Camera rejected authentication."""


class CaptchaRequired(AuthenticationError):
    """Camera requires interactive CAPTCHA authentication."""


MAX_RESPONSE_BYTES = 1024 * 1024
MAX_VOICE_BYTES = 160000  # 10 seconds, 8000 Hz, mono signed PCM16LE.
VOLUME_LEVELS = (0, 55, 60, 65, 70, 75, 80, 85, 90, 95, 100)
_FORM_FIELDS = {
    **{k: ("STREAM", k) for k in (
        "MainResolution", "MainBitrate", "MainFrame", "SubResolution", "SubBitrate", "SubFrame")},
    **{k: ("OSD", k) for k in ("DateLoc", "DateShow", "TitleLoc", "TitleShow")},
    "Vision": ("IR", "Vision"), "IRSens": ("IR", "Sens"),
    "shour": ("IR", "SHour"), "smin": ("IR", "SMin"),
    "ehour": ("IR", "EHour"), "emin": ("IR", "EMin"),
    "outvolume": ("VOLUME", "outvolume"), "involume": ("VOLUME", "involume"),
    "video_mode": ("VIDEOMODE", "mode"),
    **{k: ("VIDEOATTRIBUTE", k) for k in (
        "brightness", "contrast", "saturation", "sharpness", "dehaze")},
}


def _host(value: str) -> str:
    value = value.strip()
    if value.startswith("[") and value.endswith("]"):
        value = value[1:-1]
    if not value or any(c in value for c in "/\\@?#\r\n\t "):
        raise ValueError("Host must be a hostname or IP address, without URL or port")
    if ":" in value:
        try:
            ipaddress.IPv6Address(value)
        except ValueError:
            raise ValueError("Host must not include a port") from None
    try:
        URL.build(scheme="http", host=value)
    except ValueError as err:
        raise ValueError("Invalid camera host") from err
    return value


def _port(value: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 65535:
        raise ValueError("Invalid camera port")
    return value


def validate_position(x: int, y: int) -> None:
    if type(x) is not int or type(y) is not int or not 0 <= x <= 355 or not 0 <= y <= 90:
        raise ValueError("Camera coordinates must be integers: X 0..355, Y 0..90")


class CameraClient:
    """One camera's credentials and cookie, sharing only the HTTP connection pool."""

    def __init__(self, session: aiohttp.ClientSession, host: str, username: str,
                 password: str, http_port: int = 80, rtsp_host: str | None = None,
                 rtsp_port: int = 554, stream: int = 0) -> None:
        self._session = session
        self.host = _host(host)
        self.http_port = _port(http_port)
        self.rtsp_host = _host(rtsp_host or host)
        self.rtsp_port = _port(rtsp_port)
        if stream not in (0, 1) or isinstance(stream, bool):
            raise ValueError("Stream must be 0 or 1")
        self.stream = stream
        self._username, self._password = username, password
        self._token: str | None = None
        self._rejected = False
        self._auth_lock = asyncio.Lock()
        self._settings_lock = asyncio.Lock()
        self._ptz_lock = asyncio.Lock()
        self._base = URL.build(scheme="http", host=self.host, port=self.http_port)

    async def _exchange(self, method: str, path: str, **kwargs) -> tuple[int, str]:
        status, body = await self._exchange_bytes(method, path, **kwargs)
        return status, body.decode("utf-8", errors="replace").strip()

    async def _exchange_bytes(self, method: str, path: str, *, params=None, data=None,
                              token: str | None = None, timeout: float = 15) -> tuple[int, bytes]:
        url = self._base.with_path(path)
        headers = {"Referer": str(url), "Cookie": f"efm_session_id={token}" if token else ""}
        try:
            if self._session.closed or self._session.connector is None:
                raise CameraError("HTTP session is closed")
            # A shared session's CookieJar can override an explicit Cookie header.
            # Isolate it without making a new connection pool or owning HA's pool.
            async with aiohttp.ClientSession(
                connector=self._session.connector, connector_owner=False,
                cookie_jar=aiohttp.DummyCookieJar(),
                timeout=aiohttp.ClientTimeout(total=timeout, connect=10), trust_env=False,
            ) as isolated:
                async with isolated.request(method, url, params=params, data=data,
                                            headers=headers, allow_redirects=False) as response:
                    body = bytearray()
                    async for chunk in response.content.iter_chunked(16384):
                        body.extend(chunk)
                        if len(body) > MAX_RESPONSE_BYTES:
                            raise CameraError("Camera response exceeds size limit")
                    return response.status, bytes(body)
        except (aiohttp.ClientError, TimeoutError):
            raise CameraError("Camera connection failed") from None

    @staticmethod
    def _json(text: str) -> dict[str, Any]:
        try:
            obj = json.loads(text)
        except (ValueError, TypeError):
            raise CameraError("Camera returned invalid JSON") from None
        if not isinstance(obj, dict):
            raise CameraError("Camera returned an unexpected JSON shape")
        return obj

    async def captcha_image(self) -> tuple[str, bytes]:
        """Fetch a challenge for a person to read; it is never solved here."""
        status, name = await self._exchange("GET", "/captcha.cgi", params={"act": "nameonly"})
        if status != 200 or not re.fullmatch(r"[A-Za-z0-9]{32}", name):
            raise CameraError("Camera CAPTCHA is unavailable")
        status, image = await self._exchange_bytes("GET", f"/captcha/{name}.gif")
        if status != 200 or not image.startswith((b"GIF87a", b"GIF89a")):
            raise CameraError("Camera CAPTCHA is unavailable")
        return name, image

    async def authenticate(self, captcha: tuple[str, str] | None = None) -> None:
        """Log in once, optionally with the image name and the text a person read."""
        async with self._auth_lock:
            self._rejected = False
            await self._login(captcha)

    async def _login(self, captcha: tuple[str, str] | None = None) -> None:
        self._token = None
        if self._rejected:
            # The camera locks login behind a CAPTCHA after three rejections.
            # Polling and controls must not spend those attempts on one account.
            raise AuthenticationError("Camera rejected the supplied credentials")
        status, body = await self._exchange("GET", "/cgi/iux_get.cgi",
                                           params={"tmenu": "base", "smenu": "main"})
        if status != 200:
            # No credentials were sent yet: a busy or rebooting camera is not a
            # rejected account and must not stop HA from retrying.
            raise CameraError("Camera authentication check failed")
        preflight = self._json(body)
        session = preflight.get("SESSION")
        if not isinstance(session, dict) or "use_captcha" not in session:
            raise CameraError("Camera authentication response is unsupported")
        form = {"act": "session_id", "captcha_on": "0",
                "username": self._username, "passwd": self._password}
        if str(session["use_captcha"]) == "1":
            if captcha is None:
                raise CaptchaRequired("Camera requires CAPTCHA in its local interface")
            form |= {"captcha_on": "1", "captcha_file": captcha[0], "captcha_code": captcha[1]}
        elif str(session["use_captcha"]) != "0":
            raise CameraError("Camera authentication response is unsupported")
        status, token = await self._exchange("POST", "/login_handler.cgi", data=form)
        if "captcha" in token.lower():
            raise CaptchaRequired("Camera requires CAPTCHA in its local interface")
        if (status != 200 or token.lower() in {"fail", "error", "false", "none", "null"}
                or not re.fullmatch(r"[A-Za-z0-9._~+/-]{1,512}={0,2}", token)):
            self._rejected = True
            # Enough to tell a refusal from a camera fault, without its content.
            LOGGER.warning("Camera refused login: HTTP %s, %s characters", status, len(token))
            raise AuthenticationError("Camera rejected the supplied credentials")
        self._token = token

    async def _request(self, method: str, path: str, *, params=None, data_factory=None, timeout=15) -> str:
        if self._token is None:
            async with self._auth_lock:
                if self._token is None:
                    await self._login()
        for attempt in range(2):
            token = self._token
            status, body = await self._exchange(method, path, params=params,
                data=data_factory() if data_factory else None, token=token, timeout=timeout)
            expired = "//session_timeout" in body or status in (401, 403)
            if expired:
                if attempt:
                    # Login succeeded, so this is not a rejected account.
                    self._token = None
                    raise CameraError("Camera session could not be renewed")
                async with self._auth_lock:
                    if self._token in (None, token):
                        await self._login()
                continue
            if status != 200:
                raise CameraError(f"Camera returned HTTP {status}")
            return body
        raise CameraError("Camera session could not be renewed")

    async def _get(self, **params: str) -> dict[str, Any]:
        return self._json(await self._request("GET", "/cgi/iux_get.cgi", params=params))

    async def info(self) -> dict[str, Any]:
        raw = await self._get(tmenu="app", smenu="apply", act="caminfo")
        net = raw.get("NETINFO")
        if not isinstance(net, dict) or "HostName" not in net:
            raise CameraError("Camera information response is unsupported")
        # Web UI establishes these fields in the base information response.
        base = await self._get(tmenu="base", smenu="main")
        camera = base.get("CAMINFO", raw.get("CAMINFO", {}))
        if not isinstance(camera, dict):
            raise CameraError("Camera model information is unsupported")
        macs = raw.get("HWMAC", base.get("HWMAC", {}))
        if not isinstance(macs, dict):
            macs = {}
        mac = next((str(macs[key]) for key in ("eth", "wlan")
                    if macs.get(key) and str(macs[key]).lower() != "none"), None)
        return {"model": camera.get("Model"), "name": net["HostName"],
                "firmware": camera.get("Firmware"), "serial": None, "mac": mac,
                "raw": raw}

    async def ptz_supported(self) -> bool:
        body = await self._request("GET", "/cgi/iux_get.cgi",
                                  params={"tmenu": "player", "smenu": "live", "act": "ptz"})
        if body.strip().lower() == "none":
            return False
        obj = self._json(body)
        ptz = obj.get("PTZ")
        if ptz == "none":
            return False
        if isinstance(ptz, dict) and all(k in ptz for k in ("Cur_x", "Cur_y")):
            return True
        raise CameraError("Camera PTZ response is unsupported")

    async def ptz(self, direction: str) -> None:
        if direction not in {"left", "right", "up", "down", "center"}:
            raise ValueError("Unsupported PTZ direction")
        if not await self.ptz_supported():
            raise CameraError("Camera does not support PTZ")
        form = {"tmenu": "camera", "smenu": "camera_setup", "service_name": "ApplyPTZ",
                "Run": "center" if direction == "center" else "start"}
        if direction != "center":
            form["Direction"] = direction
        body = await self._request("POST", "/cgi/iux_set.cgi", data_factory=lambda: form.copy(),
                                   timeout=35 if direction == "center" else 15)
        self._check_ptz_ok(body, center=direction == "center")

    async def ptz_position(self) -> dict[str, int]:
        """Return raw camera coordinates; do not apply UI mirror/flip transforms."""
        raw = await self._get(tmenu="player", smenu="live", act="ptz")
        try:
            ptz = raw["PTZ"]
            if not isinstance(ptz, dict):
                raise ValueError
            x, y = (int(ptz[key]) for key in ("Cur_x", "Cur_y"))
            validate_position(x, y)
        except (KeyError, TypeError, ValueError):
            raise CameraError("Camera position is unavailable") from None
        return {"x": x, "y": y}

    async def move_to(self, x: int, y: int) -> None:
        """Apply the app's manual-coordinate command, not a camera preset slot."""
        validate_position(x, y)
        async with self._ptz_lock:
            await self.ptz_position()
            form = {"tmenu": "camera", "smenu": "camera_setup", "service_name": "ApplyPTZ",
                    "Run": "manual", "Xpoint": str(x), "Ypoint": str(y)}
            body = await self._request("POST", "/cgi/iux_set.cgi", data_factory=lambda: form.copy(), timeout=25)
            self._check_ptz_ok(body)

    @staticmethod
    def _check_ptz_ok(body: str, *, center: bool = False) -> None:
        # C200 1.092 acknowledges movement with actual motor coordinates.
        # These can differ slightly from the requested coordinates.
        value = body.strip().lower()
        if value == "ok":
            return
        if match := re.fullmatch(r"([0-9]{1,3}):([0-9]{1,2}):ok", value):
            try:
                validate_position(int(match[1]), int(match[2]))
            except ValueError:
                pass
            else:
                return
        # C200 center runs vertical then horizontal calibration. The first
        # command prints a JSON member before the CGI appends its final ',ok'.
        # Its coordinates are intermediate, not the final centered position.
        raw = body.strip()
        if center and raw.startswith('"PTZ":') and raw.endswith(",ok"):
            try:
                payload = json.loads("{" + raw[:-3] + "}")
                ptz = payload["PTZ"]
                if (set(payload) != {"PTZ"} or not isinstance(ptz, dict)
                        or ptz.get("result") != "0" or ptz.get("cmove") != "yes"):
                    raise ValueError
                coordinates = [ptz[key] for key in ("Cur_x", "Cur_y")]
                if any(not isinstance(v, str) or not re.fullmatch(r"[0-9]{1,3}", v)
                       for v in coordinates):
                    raise ValueError
                validate_position(*(int(v) for v in coordinates))
            except (KeyError, TypeError, ValueError):
                pass
            else:
                return
        raise CameraError("Camera did not confirm PTZ movement")

    @staticmethod
    def _check_ok(body: str) -> None:
        if body.strip().lower() != "ok":
            raise CameraError("Camera did not confirm the operation")

    async def send_voice(self, pcm: bytes) -> None:
        """Upload 8000 Hz mono signed PCM16LE bytes, without a WAV header."""
        if not isinstance(pcm, bytes) or not pcm or len(pcm) % 2 or len(pcm) > MAX_VOICE_BYTES:
            raise ValueError("Invalid PCM length")
        if pcm.startswith(b"RIFF"):
            raise ValueError("Voice upload requires raw PCM, not a WAV file")
        def form():
            # The camera parses the first header line of each multipart part
            # for its name. FormData puts Content-Type before disposition and
            # is silently ignored by this firmware, despite HTTP 200.
            data = aiohttp.MultipartWriter("form-data")
            for key, val in {"tmenu": "app", "smenu": "apply", "service_name": "ApplyPlayVoice"}.items():
                part = aiohttp.payload.BytesPayload(val.encode("ascii"), headers={
                    "Content-Disposition": f'form-data; name="{key}"',
                })
                part.headers.pop("Content-Type", None)
                data.append_payload(part)
            voice_part = aiohttp.payload.BytesPayload(pcm)
            voice_part.headers.clear()
            voice_part.headers.update({
                "Content-Disposition": 'form-data; name="VoiceFile"; filename="VoiceFile"',
                "Content-Type": "application/octet-stream",
            })
            data.append_payload(voice_part)
            return data
        body = await self._request("POST", "/cgi/iux_set.cgi", data_factory=form)
        # Both models return "ok" for the app-compatible multipart format.
        # Empty HTTP 200 can mean the firmware ignored malformed form fields.
        self._check_ok(body)

    async def motion_events(self) -> tuple[str, ...]:
        """Read retained local motion occurrences without relying on camera clock order."""
        raw = await self._get(tmenu="record_event", smenu="event", act="meventlog",
                              lastlog="1970-01-01_00:00:00")
        rows = raw.get("meventlog")
        if not isinstance(rows, list):
            raise CameraError("Camera motion event response is unsupported")
        events = set()
        for row in rows:
            if not isinstance(row, dict) or not isinstance(row.get("mevent"), str):
                raise CameraError("Camera motion event response is unsupported")
            value = row["mevent"]
            if value == "null":
                continue
            if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}_[0-9]{2}:[0-9]{2}:[0-9]{2}", value):
                raise CameraError("Camera motion event timestamp is invalid")
            try:
                datetime.strptime(value, "%Y-%m-%d_%H:%M:%S")
            except ValueError:
                raise CameraError("Camera motion event timestamp is invalid") from None
            events.add(value)
        return tuple(sorted(events))

    async def motion_settings(self) -> dict[str, Any]:
        """Read detection configuration, not a live motion event."""
        raw = await self._get(tmenu="record_event", smenu="event", act="config")
        sens = raw.get("SENS")
        if not isinstance(sens, dict) or str(sens.get("RUN")) not in {"0", "1"}:
            raise CameraError("Motion detection settings are unavailable")
        return {"enabled": str(sens["RUN"]) == "1", "blocks": sens.get("EBLOCK")}

    async def set_motion_detection(self, enabled: bool) -> None:
        """Use the official Run-only toggle; preserve sensitivity and regions."""
        if not isinstance(enabled, bool):
            raise ValueError("Motion detection requires a boolean")
        async with self._settings_lock:
            current = await self.motion_settings()
            if enabled and (not isinstance(current["blocks"], str) or "1" not in current["blocks"]):
                raise CameraError("Configure a motion detection region in the camera settings first")
            form = {"tmenu": "record_event", "smenu": "event", "service_name": "ApplyMdBlock",
                    "Run": "start" if enabled else "stop"}
            self._check_ok(await self._request("POST", "/cgi/iux_set.cgi", data_factory=lambda: form.copy()))
            if (await self.motion_settings())["enabled"] != enabled:
                raise CameraError("Camera did not apply the motion detection setting")

    async def settings(self) -> dict[str, Any]:
        raw = await self._get(tmenu="camera", smenu="camera_setup", act="config")
        volume, ir = raw.get("VOLUME", {}), raw.get("IR", {})
        def level(key):
            try:
                return VOLUME_LEVELS.index(int(volume[key]))
            except (KeyError, TypeError, ValueError):
                return None
        return {"speaker_volume": level("outvolume"), "microphone_volume": level("involume"),
                "night_vision": ir.get("Vision") if isinstance(ir, dict) else None, "raw": raw}

    async def set_settings(self, updates: dict[str, Any]) -> None:
        """Merge a complete observed form; refuse partial/incompatible schemas."""
        if not updates or set(updates) - {"speaker_volume", "microphone_volume", "night_vision"}:
            raise ValueError("Unsupported camera settings")
        for key, value in updates.items():
            if key.endswith("volume"):
                if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 10:
                    raise ValueError("Volume must be a level from 0 to 10")
            elif value not in {"auto", "day", "night", "sched"}:
                raise ValueError("Unsupported night vision mode")
        async with self._settings_lock:
            raw = (await self.settings())["raw"]
            form = {"tmenu": "camera", "smenu": "camera_setup", "service_name": "apply"}
            for field, (section, key) in _FORM_FIELDS.items():
                value = raw.get(section, {}).get(key) if isinstance(raw.get(section), dict) else None
                if value is None or isinstance(value, (dict, list)):
                    raise CameraError("Incomplete camera settings; refusing partial update")
                if field in {"DateShow", "TitleShow"}:
                    if str(value) not in {"0", "1"}:
                        raise CameraError("Unsupported OSD setting; refusing partial update")
                    value = "on" if str(value) == "1" else "off"
                form[field] = str(value)
            ptz = raw.get("PTZ")
            if isinstance(ptz, dict) and "Startpoint" in ptz:
                form["Startpoint"] = str(ptz["Startpoint"])
            elif ptz != "none":
                raise CameraError("Unknown PTZ settings; refusing partial update")
            for key, value in updates.items():
                if key == "night_vision":
                    form["Vision"] = value
                else:
                    form["outvolume" if key == "speaker_volume" else "involume"] = str(VOLUME_LEVELS[value])
            self._check_ok(await self._request("POST", "/cgi/iux_set.cgi", data_factory=lambda: form.copy()))

    def stream_url(self) -> str:
        host = f"[{self.rtsp_host}]" if ":" in self.rtsp_host else self.rtsp_host
        credentials = f"{quote(self._username, safe='')}:{quote(self._password, safe='')}@"
        return f"rtsp://{credentials}{host}:{self.rtsp_port}/stream_ch00_{self.stream}"
