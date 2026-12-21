# C200 coordinate presets: shipped-artifact evidence

APK: ipTIME CAM 1.78, SHA-256 `d49033f8dc365b5e9e07d0ad58297afe32726b23909d82334779c19d446f5507`. These are static observations; this analysis did not contact either camera.

## Contract

- Read current raw coordinates: authenticated `GET /cgi/iux_get.cgi?tmenu=player&smenu=live&act=ptz`; JSON `PTZ.Cur_x` and `PTZ.Cur_y` are parsed as integers. `PTZ="none"` means unsupported in the app's handled response.
- Move to raw coordinates: authenticated form `POST /cgi/iux_set.cgi`, fields `tmenu=camera`, `smenu=camera_setup`, `service_name=ApplyPTZ`, `Run=manual`, `Xpoint=<integer>`, `Ypoint=<integer>`.
- The app uses a 25,000 ms read timeout for a non-null coordinate point, compared with 10,000 ms for ordinary directional commands. Existing PTZ caller evidence treats an `ok` response as success and performs a position refresh.
- The inspected app accepts x in 0..355 and y in 0..90 inclusive for stored presets. These are the raw integer coordinate space; the inspected code does not prove calibrated physical angular accuracy. UI mirror/flip transforms happen before sending coordinates. Store the raw getter values and send them back without applying a second transform.

## Presets live in the app, not demonstrated camera slots

`Utils.load_pt_preset` reads Android SharedPreferences named `PRESET_STORAGE`, keyed by the camera serial. Value shape is `{"PRESET":[{"index":1,"x":100,"y":20}]}`. It accepts app slot indices 1..5 and valid coordinate bounds. `Utils.save_pt_preset` writes the same local JSON. `PlayerFragment.onCreateView` loads that map, and the save button in `onClick` updates it.

There is no list/goto-by-slot camera API established by this evidence. HA should store named coordinate presets locally and invoke the manual-coordinate command. The app's five-slot UI limit is not a camera protocol limit, so six existing HA coordinate presets can be retained without inventing a sixth device slot.

## Evidence references

- `Utils.load_pt_preset`: `ev_df9d9fcff09efb746e724667ea723f5613512c6ca2b23ae3a108d5d047a6302f`
- `Utils.save_pt_preset`: `ev_ccfe47ae2aa4b8e66023a6d159ef166b676ed07d24eaa7312ae88ef640cd3c6e`
- `Utils` field `PRESET_PREFER_NAME="PRESET_STORAGE"`: parent class `ev_f234a9e183c79c33b330f5889e027ffe49eed262e107c09a09986ccd00a93320`
- `PlayerFragment.onCreateView`: `ev_8ec70bbf63b0e6e374ba38b3c19045706f78852017395fdae4d7cb1bee4ad7f6`
- `PlayerFragment.onClick`: `ev_de9604c5b66703b89648681910f0bd538364d48c685b7070e4829fecb73a9b47` (large JADX body has awkward control-flow recovery; rely on explicit map load/save statements, not decompiled branching for every button).
- `getCurrentPT_For_Saving_Preset`: `ev_0137c4b42ca105211adbcb371b0a686d97311bf21003ea117efc5d287dbf20a4` (mirror/flip/rotation transforms).
- Earlier retained `requestPTZControl`: `ev_27a4e6e0ab098f4c81c49f73ae228f6b247a943a47e820683ea538e9e5e9aff0`, source `../model-ptz/requestPTZControl.java.txt`.
- Earlier retained `requestPTZ_position`: `ev_16daee6bdebe8eabeb76876e67fc97fb8015b83dadd6275e3e267b5b8dd2b109`, source `../model-ptz/requestPTZ_position.java.txt`.
- Firmware 1.094 `../firmware/c200-rootfs/usr/www/base/js/nav.js:418-430` independently constructs `Run=manual`, `Xpoint`, `Ypoint` with mirror/flip UI transforms.

`rea-evidence.json` exports this pass's 27 evidence records. Prior PTZ method evidence remains in `../model-ptz/`. No repository source or live state was changed.
