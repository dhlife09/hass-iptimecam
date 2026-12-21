# ipTIME CAM 1.78 static inventory

Scope: Python standard-library ZIP inventory, DEX string/type/class/method tables, and printable native-library strings. No APK execution, device probes, credentials, or third-party endpoint requests. These are candidate protocol leads, not proof that a device accepts a request or that a string is reachable.

## Artifact identity

- Base APK: `kr.co.iptime.iptime_cam.apk`, SHA-256 `d49033f8dc365b5e9e07d0ad58297afe32726b23909d82334779c19d446f5507`.
- Native split: `config.armeabi_v7a.apk`, SHA-256 `307dfbf062a8cc7b995da25f0eae59f69fdf69dfa593e582d8aa3ab5468ae86f`.
- Base has `classes.dex` (62,371 strings) and `classes2.dex` (15,327 strings).
- Native ABI observed: armeabi-v7a. Libraries: `libIpdiskNdk.so`, FFmpeg libraries, `librecord-stream2.so`, `libvlc.so`, `libvlcjni.so`, `libc++_shared.so`.
- No TUTK/IOTC-named native library observed. This does not exclude a protocol implemented under another name.

## Model and transport candidates

The following indexes refer to **classes2.dex** string IDs in the retained JSON:

| Evidence | String indexes |
|---|---|
| Both model constants `MODEL_C200` / `MODEL_C200E` | 4487 / 4488 |
| Model identifiers `c200` / `c200e` | 7794 / 7795 |
| Product labels `ipTIME C200` / `ipTIME C200E` | 10204 / 10205 |
| Login endpoint `/cgi/base/login.cgi` | 818 |
| General read endpoint `/cgi/iux_get.cgi` (multiple selectors) | 821–847 |
| Write endpoint `/cgi/iux_set.cgi` | 848 |
| Local RTSP URL template `rtsp://%s:%d/%s` | 13119 |
| VLC `--rtsp-tcp` option | 636 |
| ONVIF GetCapabilities/GetProfiles/GetStreamUri SOAP actions | 172–174 |

ONVIF strings can reflect the app's generic ONVIF-camera support. They do **not** prove C200/C200E themselves implement every ONVIF operation.

## Candidate feature mapping

- PTZ: read `/cgi/iux_get.cgi?tmenu=player&smenu=live&act=ptz` (841); write payload templates `tmenu=camera&smenu=camera_setup&service_name=ApplyPTZ&Run=...` (14350–14356). Explicit variants: center, manual Xpoint/Ypoint, start+up/down/left/right. Required stop operation and authentication still need code inspection.
- Video mode: `tmenu=player&smenu=live&service_name=ApplyVideoMode&mode=` (14393).
- Motion: read event config / meventlog (844–845); ApplyMdSens, ApplyMdBlock start/stop, ApplyEventSnapshot (14394–14397).
- SD recording: GetDayList and GetFileList (842–843), record config/status (846–847), ApplySchedule (14399).
- Snapshot: `/motion_alarm_snapshot.jpg` (865), `get_cam_snapshot` / `get_motion_event_alarm_snapshot` method names.
- RTSP: config/status (827–828), ApplyRtspOp (14385).
- Other app features: camera/system/network/wireless settings, NAS recording, firmware operations. Presence is inventoried only; do not execute these endpoints as part of read-only validation.

## Best decompilation seeds

All are in `kr.co.iptime.iptime_cam`:

1. `iptimeCamConnection`: `Login`, `generateCNonce`, `sessionRefresh`, `sendViaHttpURLConnection`, `sendviaHttpURLConnectionPost`, `getQuery`, `postQuery`, `get_iptimecam_info`, `get_cam_snapshot`, `requestPTZControl`, `requestPTZ_position`.
2. `IptimeSettingManager`: `configure_setting_menu`, `getSettingInfo`, `parseData`, `setMotionNotification`.
3. `utils.iptimeCAM_settings`: settings field inventory.
4. `ipCAM_Obj`: model, address, port and connection fields.
5. `iptime_cam_settings.cameraSettingFragment`, `motionSettingFragment`, `recordScheduleFragment`, `rtsp_setting_fragment`.

`HttpConnection` has `doLogin` and `parseCamList`, but names also suggest NAS handling. Determine its caller path before attributing it to direct camera login.

## Retained files

- `static-inventory.json`: ZIP members, hashes, selected DEX/native strings with offsets.
- `kr.co.iptime.iptime_cam-classes.dex-strings.json` and `...classes2.dex-strings.json`: complete DEX string tables.
- `focused-class-inventory.json`: selected class definitions, fields and methods with prototypes, method IDs and code offsets.
- `inventory.py`, `class_inventory.py`: reproducible standard-library parsers.

No model capability difference, login algorithm, request encoding, live response shape, or complete HA compatibility has yet been established by this inventory.
