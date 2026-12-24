# Local protocol implementation

This client is reconstructed from ipTIME CAM 1.78 and official C200/C200E
firmware 1.094. Its automated tests use a synthetic HTTP server; they do not
claim physical-camera acceptance. Neither the APK nor firmware is redistributed.

## Authentication and transport

`GET /cgi/iux_get.cgi?tmenu=base&smenu=main` supplies
`SESSION.use_captcha`. If CAPTCHA is required, the client raises
`CaptchaRequired`; it does not automate or bypass the challenge.
HA then shows the camera's image from `GET /captcha.cgi?act=nameonly` and
`GET /captcha/<name>.gif`. The text a person types is sent once with the login as
`captcha_on=1`, `captcha_file` and `captcha_code`. Fetching an image was checked
on a C200 1.092; submitting one was tested only against a synthetic server.

`POST /login_handler.cgi` sends URL-encoded `act=session_id`, `captcha_on=0`,
`username`, and `passwd`. The returned token is attached to subsequent requests
as `Cookie: efm_session_id=<token>`. A response containing `//session_timeout`
or HTTP 401/403 causes one reauthentication and one retry. Network failures and
ambiguous operation failures are not automatically replayed.

### CAPTCHA lockout

Static analysis of `login_handler.cgi` in C200 firmware 1.094 shows a counter
named `login_trial_count_<REMOTE_ADDR>`. A username, password or CAPTCHA mismatch
increments it and a successful login removes it. With the default
`max_login_trial_count` of 3, the third consecutive failure makes the preflight
return `use_captcha=1` for that address. No time-based expiry was found in this
binary. Clients behind one proxy share its address and therefore its counter; a
login from another address does not clear it. This was not exercised on a device.

A failed preflight (HTTP error or missing `SESSION`) happens before credentials
are sent, so it is reported as a retryable connection failure, not a rejection.

After a rejection the client does not send the same account again for polling,
controls or automations; only setup, reload or submitting the account form does.
A session that ends again right after a successful login is a retryable failure.

Each camera keeps its own token. Request sessions use `DummyCookieJar` and share
the supplied aiohttp session's connection pool without taking ownership of it.
This prevents the shared session's cookie jar from overwriting a camera token.
Redirects are not followed, environment HTTP proxies are not used, and response
bodies are limited to 1 MiB. Errors omit credentials, tokens and response bodies.

Evidence: REA `iptimeCamConnection.Login`, `getNeedCaptcha`, `getQuery`,
`sessionRefresh`, and `sendViaHttpURLConnection`; firmware web `base/js/nav.js`.
The APK also contains a legacy Basic-auth branch, not implemented here because
the session-cookie path is the selected 1.094 workflow.

## Information and stream endpoint

The app requests `tmenu=app&smenu=apply&act=caminfo`. Its onboarding parser uses
`NETINFO.HostName`, `RTSPPort`, and `RTSPURL0`. Firmware base metadata declares
`CAMINFO.Model` and `CAMINFO.Firmware`; network information declares
`HWMAC.eth/wlan`. `info()` normalizes name/model/firmware/MAC, with `serial=None`
because a persistent serial field has not been verified. MAC should be preferred
for device identity. The QR matching number is not a persistent serial number.

The client uses the explicitly configured RTSP host/port, not a LAN address
advertised by the camera. HTTP and RTSP endpoints may be configured independently. Main and substream
paths are `stream_ch00_0` and `stream_ch00_1`. Username/password components are
percent-encoded. An RTSP URL contains credentials and must not be logged.

## PTZ

Named presets are stored by HA, not discovered as camera slots. The app itself
stores raw `x/y` points in per-camera Android preferences. A coordinate move uses
`tmenu=camera`, `smenu=camera_setup`, `service_name=ApplyPTZ`, `Run=manual`,
`Xpoint` and `Ypoint`. The app validates X 0..355 and Y 0..90 and uses a 25-second
read timeout for this move. Read the raw `PTZ.Cur_x/Cur_y` values when saving a
position; do not reapply the app UI's mirror/flip transformation. App UI slot
limits do not represent a device-side preset limit.

C200 1.092 also returns `X:Y:ok` for a successful move. The client accepts
this format only with valid integer coordinates, as well as literal `ok`.
Live coordinate readback differed from the requested point by one unit, so
command acceptance does not imply exact motor positioning.

Read: `tmenu=player&smenu=live&act=ptz`. A `PTZ` object with `Cur_x/Cur_y`
indicates support; `none` indicates unsupported. Malformed data is an error.

Write: `POST /cgi/iux_set.cgi`, `tmenu=camera`, `smenu=camera_setup`,
`service_name=ApplyPTZ`, `Run=start`, and `Direction=left/right/up/down`.
Center uses `Run=center` without a direction and the app's 35-second read timeout.
The client checks support before
writing. No invented PTZ `Run=stop`, continuous-motion, or calibration command is
exposed. Physical motion and stopping behavior still need device validation.

Evidence: REA `requestPTZControl` / `requestPTZ_position`, and firmware
`usr/www/base/js/nav.js` (the `cstop` mouseup block is commented out).

## Voice

The app records mono 8000 Hz signed PCM16LE and uploads raw bytes without a WAV
header. The client accepts even, nonempty buffers of at most 160,000 bytes
(10 seconds). These checks cannot prove the semantic audio format of arbitrary
input bytes; conversion is the caller's responsibility.

Upload is multipart `POST /cgi/iux_set.cgi` with `tmenu=app`, `smenu=apply`,
`service_name=ApplyPlayVoice`, and binary field `VoiceFile` (filename `VoiceFile`,
content type `application/octet-stream`). The multipart body is rebuilt for an
explicit session-expiry retry. No configuration-restore branch is exposed.

Each part must put `Content-Disposition` first. Text fields omit `Content-Type`;
the file part includes it after disposition. The firmware reads field names
from the first header line instead of handling arbitrary MIME header order.
The default aiohttp FormData order was silently ignored with an empty HTTP 200.
After matching the app's framing, both C200 and C200E 1.092 returned `ok`.
The client now requires that acknowledgement and rejects empty responses.
Acknowledgement alone still does not prove audible speaker playback.

This is recorded-message playback, not evidence of continuous full-duplex
talkback. Evidence: APK `VoiceRecordingThread`, DEX field initialization and
`iptimeCamConnection.send_file` true branch.

### Listening audio codec

Both shipped firmware images set `codec_audio=pcm_mulaw`,
`codec_sample_rate=8000`, and `codec_channels=1` for both profiles in
`etc/conf/peacock.json` (lines 17 and 26). These static G.711 mu-law values do
not establish the running device's codec. On 2026-12-01, C200E 1.092 emitted
**AAC, 8000 Hz, mono** over RTSP/TCP when its microphone level was temporarily
set to 1. At level 0 it advertised only H.264 video. Real FFmpeg decoded a
video frame and converted the AAC track to MP3 in memory. The microphone was
restored to 0 after 6.58 seconds and all settings matched the baseline.

HA's HLS path supports AAC/MP3. For a device that emits G.711, the card's
separate FFmpeg-to-MP3 listening path provides conversion. No selectable audio
encoder was found in the shipped web settings. None of these paths require
the vendor cloud or go2rtc. C200's current audio codec and end-to-end HA browser
playback still need live checks.

#### Audio over HA's go2rtc (WebRTC)

On 2026-12-24, HA 2026.9.4 answered WebRTC offers for C200E with
`a=inactive` audio although its HLS playlist listed `mp4a.40.2`. Either of two
causes is sufficient; both were reproduced with go2rtc 1.9.14 and a synthetic
camera:

- The 1.094 firmware advertises `MP4A-LATM/8000/1`. go2rtc 1.9.14 republishes
  that track as `m= 0` instead of `m=audio 0`, so HA's FFmpeg transcoder, which
  reads the stream back from go2rtc, finds no audio.
- HA names the stream after the unique ID and escapes `:` as `%3A`. go2rtc
  unescapes the name when the transcoder asks for it and returns 404.

The frontend switched from WebRTC to HLS once HLS was ready, because only HLS
had audio, and then restarted WebRTC. `webrtc.py` therefore registers an
FFmpeg source that reads audio directly from the camera. The LATM format of the
running C200E firmware (1.092) was not captured.

## Settings updates

Read: `tmenu=camera&smenu=camera_setup&act=config`. Public settings are:

| Client key | Device field | Values |
| --- | --- | --- |
| `speaker_volume` | `VOLUME.outvolume` | UI level 0..10 → 0,55,60,…,100 |
| `microphone_volume` | `VOLUME.involume` | Same mapping |
| `night_vision` | `IR.Vision` | `auto`, `day`, `night`, `sched` |

The firmware's general `service_name=apply` sends a full form. The client first
reads and reconstructs all fields used by the shipped web form, then merges the
requested change. It preserves main/substream settings, OSD positions/toggles,
IR sensitivity/schedule, PTZ start position when present, volumes, video mode,
and picture attributes. Missing/unknown fields cause a refusal before POST;
they are never replaced with guessed defaults. A per-camera lock serializes
this client's read/modify/write operations. Changes made by other clients
between the read and write cannot be made atomic by this protocol.

`IRSens` comes from `IR.Sens` (`C_IR_Sens` in the shipped HTML), and schedule
fields come from `SHour/SMin/EHour/EMin`. OSD `DateShow/TitleShow` 0/1 becomes
form values `off/on`. Settings form fields and enums are evidenced in
`camera/camera_setup/js/main.js`, its HTML, and `lang/kr.js`, identical between
the two firmware images. These setters remain unverified on physical cameras.

Only literal `ok` confirms a mutation. An unrecognized success format raises
an error rather than claiming success. Real-device response fixtures can extend
the parser after validation.
