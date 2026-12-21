# REA PTZ and capability findings

These observations come from REA 7.0.0 with JADX headless 0.8.0 against base APK SHA-256 `d49033f8dc365b5e9e07d0ad58297afe32726b23909d82334779c19d446f5507`. They describe decompiled app behavior; neither camera was contacted.

## PTZ transport and command assembly

`iptimeCamConnection.requestPTZControl` constructs the local base address from the camera's IP and HTTP port (or the app's DDNS address when configured external), then POSTs to `/cgi/iux_set.cgi` with the existing session ID.

Common body prefix: `tmenu=camera&smenu=camera_setup&service_name=ApplyPTZ`.

| App input | Body suffix |
|---|---|
| direction 0 | `&Run=start&Direction=left` |
| direction 1 | `&Run=start&Direction=up` |
| direction 2 | `&Run=start&Direction=right` |
| direction 3 | `&Run=start&Direction=down` |
| direction 6 | `&Run=center` |
| non-null coordinate Point | `&Run=manual&Xpoint=<x>&Ypoint=<y>` |
| other direction input | `&Run=` |

Do not invent `Run=stop`: the inspected assembly has an empty Run fallback, but its semantics and relevant caller inputs are not established. Direction duration and camera movement limits also require device validation.

Evidence: `requestPTZControl.json`, `ev_27a4e6e0ab098f4c81c49f73ae228f6b247a943a47e820683ea538e9e5e9aff0`.

## Capability and position query

`requestPTZ_position` GETs `/cgi/iux_get.cgi?tmenu=player&smenu=live&act=ptz` using the camera's session ID. A response containing `none` yields the `PTZ_NOT_SUPPORT_MODEL` sentinel for both coordinates. Otherwise it parses JSON object `PTZ`, string fields `Cur_x` and `Cur_y`, as integer coordinates. Missing responses and parsing failures return null.

This supports capability-driven entity creation in HA: distinguish explicit unsupported responses from communication or parsing failures. It does **not** establish which of C200/C200E returns which response.

Evidence: `requestPTZ_position.json`, `ev_16daee6bdebe8eabeb76876e67fc97fb8015b83dadd6275e3e267b5b8dd2b109`.

## Caller behavior and session recovery

`PlayerFragment.ptz_thread.run` retrieves the cached session before calling PTZ. If the response contains `//session_timeout`, it calls `sessionRefresh`; CAPTCHA-required results open the app dialog, failure is treated as failure, and successful refreshed sessions are saved before retrying the command once. A result containing `ok` triggers a position query except for range requests. The app then waits 2 seconds and updates UI coordinates. The displayed center is set to (177, 30), with mirror/flip coordinate transformations; these UI assumptions do not prove hardware movement boundaries.

Evidence: `ptz_thread_run.json`, `ev_7187d4f63bf82e529b528c1c5558367f3291c94f8065b455164c112246386534`.

## Model capability gating: partially answered

`IptimeSettingManager.configure_setting_menu` branches on `bSupport_external_connection`, `bShow_RTSP_Connection_Menu`, and `settings.mEvent_block_support_status`. The inspected method does not compare C200/C200E model names. The origins of those settings flags were not investigated in this bounded pass.

Evidence: `configure_setting_menu.json`, `ev_307192510cc44df8fd987822753d45e260f55d78a78f0cf0acafee98593edd89`.

Both models are explicitly named in the earlier DEX inventory. Exact differences in PTZ, IR, motion, audio, recording, and firmware support remain unresolved. Recommend one shared API client with runtime capabilities, plus model/firmware adaptations only where real responses establish a difference.

## Scope and remaining work

- 5 method reads and 1 class inventory through REA; full Evidence JSON retained alongside extracted source text and `evidence-index.json`.
- `initAndFill_CamInfo` fills connection/account UI only and adds no model capability evidence; retained for completeness.
- Main agent independently investigates login/session and other API settings.
- No app execution, device request, movement command, setting change, reset, or firmware operation was performed.
