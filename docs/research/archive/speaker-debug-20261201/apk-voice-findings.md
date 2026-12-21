# APK voice upload re-audit — 2026-12-01

Scope: offline APK evidence and existing source/test inspection only. No camera requests or repository edits. Parent agent separately analyzes firmware and performs any live validation.

## Format and capture

Artifact: `../input/kr.co.iptime.iptime_cam.apk`, SHA-256 `d49033f8dc365b5e9e07d0ad58297afe32726b23909d82334779c19d446f5507`.

`classes2.dex`, `PlayerFragment$VoiceRecordingThread.<init>`, method 3257, code offset 417448, has these assignments (raw code units retained in `voice-constructor-dex.json`):

- `const/16 v1, 0x1f40` (8000), `iput v1, v0, field 0x0560` = mSampleRate.
- `const/16 v1, 0x0010` (16), `iput v1, v0, field 0x055e` = mChannelCount = Android CHANNEL_IN_MONO.
- `const/4 v1, 2`, `iput v1, v0, field 0x055a` = mAudioFormat = Android ENCODING_PCM_16BIT.

`run()` calls AudioRecord with these fields and audio source 6 (VOICE_RECOGNITION) or 1 (MIC). It writes each byte[] read directly to record_file.tmp, with exactly the returned count. It performs no PCM gain, codec encoding, WAV header generation, or endian conversion. For the supplied ARMv7 Android target, this is native little-endian signed 16-bit mono PCM, 8000 Hz. The HA payload format therefore matches the original app. Original run() source: `3-run.txt`; REA `ev_3c335c20525157c72df6552c082d16196a13c981e00a4fd5d84d931c22a439b5` in `../audio-local-mcp-evidence.json`.

## Original upload contract

`iptimeCamConnection.send_file(..., true)` POSTs to `/cgi/iux_set.cgi` with Cookie `efm_session_id=<session>` and Referer equal to the URL. It sets `Connection: close`, multipart boundary `--------ipcamFileTransferBoundary`, and 10-second connect/read timeouts. Exact retained method: `6-send_file.txt`; REA `ev_625c0fc3e62ecbf52b13efa60461fdcd818cc13dae6e0711f7cc7a0cde98310a`.

Part order is tmenu=app, smenu=apply, service_name=ApplyPlayVoice, VoiceFile. EVERY part starts with Content-Disposition immediately after the boundary line. Text fields have NO Content-Type header. File has Content-Disposition first (`name="VoiceFile"; filename="VoiceFile"`), then `Content-Type: application/octet-stream`, blank line, raw PCM bytes. CRLF is used throughout and a closing multipart delimiter follows. No other enabling or state fields are sent by this method.

The exact app text-field sequence is:

```
----------ipcamFileTransferBoundary\r\n
Content-Disposition: form-data; name="tmenu"\r\n
\r\n
app\r\n
```

## Concrete discrepancy in HA transport

Offline serialization using the repository environment's aiohttp 3.14.5 showed its FormData output starts ALL parts with Content-Type, followed by Content-Disposition. This includes the three text parts and VoiceFile. The original app has the opposite header order and no text Content-Type. Field names, filename, file MIME type and logical field values otherwise match.

The parent independently reports firmware's multipart parser reads the first header line after the boundary as Content-Disposition. Combined with this APK/local-serialization comparison, header ordering is the leading concrete mismatch. This subtask did not independently validate that parser or audible playback. Boundary randomness and keep-alive also differ but have no evidence of causing the issue.

## Enabling and volume

`SoundRecord` toggles recording/UI flags and starts/stops the thread. `run()` obtains session state and uploads; it retries only after session_timeout/sessionRefresh. Neither contains an additional remote playback-enable request. `onClick` record-button source likewise directly calls SoundRecord; the JADX output contains malformed condition reconstruction, so no claim is made about exact UI gating. Complete new callsite/reference evidence is in `apk-callsite-evidence.json`: onClick parent `ev_20be7c0c67aeab44e064f81ab00d9b72e1515609a321a02e0ad31ff95cef2013`, reference parent `ev_9f0e2066cde4181f8d95b8db33b9fe3ece67fcd1a163f257cc8ef9f98c8c74d7`.

Both shipped firmware trees' `usr/www/camera/camera_setup/lang/kr.js` map speaker UI levels 0..10 to 0,55,60,65,70,75,80,85,90,95,100. Thus the temporary HA speaker level 2 corresponds to firmware outvolume=60, matching shipped UI. This is not a demonstrated scaling mismatch. This does not establish current hardware speaker state.

## Tests and validation limit

The existing test_client.py fake camera uses aiohttp request.multipart(), which accepts either header order. It only checks decoded form fields and uses a stubbed response. That test could pass while a simplistic embedded firmware parser silently rejects the actual wire representation. Regression should compare raw multipart bytes/first header lines to the app contract or use a deliberately strict parser fixture, not only an RFC-compliant multipart decoder.

Earlier silence probes verified transport only. The latest browser-128-speaker.mjs creates a nonzero 660 Hz PCM tone (amplitude 7000, enveloped pulses), so the user's report of hearing nothing is meaningful and cannot be dismissed as an all-zero test. HTTP 200 with an empty body is not playback confirmation. No live outcome is asserted here.
