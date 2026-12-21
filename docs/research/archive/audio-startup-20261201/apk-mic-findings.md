# C200 microphone startup — focused APK audit, 2026-12-01

Scope: retained APK evidence plus five narrowly selected Java methods/class metadata. No camera requests, microphone changes, live-device tests, repository edits, or native-target changes. User-observed live FFmpeg symptoms are supplied by the parent and not independently reproduced here.

APK: `../input/kr.co.iptime.iptime_cam.apk`; SHA-256 `d49033f8dc365b5e9e07d0ad58297afe32726b23909d82334779c19d446f5507`.

## Microphone level is not transformed differently

REA `cameraSettingFragment.ActionThread.run`, parent evidence `ev_b03950cafa31013c29c494b6cc2b4d76186ac4e00be60b286bec5bddd7e4adb6`, summary `ev_ab43d57fdacbd42d9b3d640de7689bffd1a0411429edc05df28cf1b6937cfea6`, complete returned Java body (18,790 characters):

```java
String str8 = str + "/cgi/iux_set.cgi";
StringBuilder sb = new StringBuilder("");
if (this.m_nMode == 0) {
    sb.append("tmenu=camera&smenu=camera_setup&service_name=apply");
    String str9 = "0";
    // Other camera settings preserved here.
    sb.append("&involume=");
    switch (cameraSettingFragment.this.mic_volume_idx) {
        case 0: break;
        case 1: str9 = "55"; break;
        case 2: str9 = "60"; break;
        case 3: str9 = "65"; break;
        case 4: str9 = "70"; break;
        case 5: str9 = "75"; break;
        case 6: str9 = "80"; break;
        case 7: str9 = "85"; break;
        case 8: str9 = "90"; break;
        case 9: str9 = "95"; break;
        case 10: str9 = "100"; break;
        default: str9 = str14; break;
    }
    sb.append(str9);
}
```

Thus the app's UI level 1 is exactly involume=55; mute is 0. The speaker uses the same scale separately. The class static initializer labels volume_array as mute,1,...,10 (`<clinit>` smali evidence parent `ev_38a6f2d3f2da8e50ab519c21d401f9396e813ce7b9acf4d4fa804605accf6bcd`). This agrees with the shipped C200/C200E web UI in `../firmware/{c200,c200e}-rootfs/usr/www/camera/camera_setup/lang/kr.js` and the HA mapping.

The ordinary apply branch contains the following parameter names: tmenu, smenu, service_name, optional Startpoint, Vision, shour, smin, ehour, emin, IRSens, DateShow, DateLoc, TitleShow, TitleLoc, MainResolution, MainBitrate, MainFrame, SubResolution, SubBitrate, SubFrame, outvolume, involume, video_mode, brightness, saturation, contrast, sharpness, dehaze. There is no separate audio-enable parameter or audio-codec parameter in this inspected branch. After assembly it makes one sendviaHttpURLConnectionPost call, with a session refresh/retry only if session_timeout is returned. The alternate advanced-settings branch sets bitrate_mode and video GOP/QP values.

JADX emits duplicated-block warnings for this method, so exact branch reconstruction outside the shown straightforward switch is less reliable. The volume literals and query parameter assembly are explicit. This inspection does not prove no other app feature can alter audio state.

## Playback uses ordinary LibVLC RTSP/TCP

Existing `PlayerFragment.createPlayer` complete evidence: `../audio-local-mcp-evidence.json`, record `ev_db89b1dbc6cca96411249ee72aa009ca25fbe00bc82f56b103bd9246e1bc68e1`; extracted source `../speaker-debug-20261201/12-createPlayer.txt`.

When `mCamObj.nUseStreamHttp == 0`, the app creates LibVLC with:

```
--rtsp-tcp
--rtsp-frame-buffer-size=500000
--rtp-timeout=3
--network-caching=500
```

It always adds `--vout=android_display`. Media is constructed from `this.mFilePath`, receives `:network-caching=500`, is assigned to the player, then `mMediaPlayer.play()` is called. There is no model-name check, separate microphone-enable API, per-track SETUP instruction, audio-only selection, or explicit audio codec selection in this method. It does not add --no-audio. The actual RTSP track order is delegated to bundled LibVLC native code and is NOT established by this Java evidence.

`PlayerFragment.request_streaming(boolean)` sets a local mbIsRtspRunning flag. On true it calls refresh_player; on false it cancels local connectivity work/voice recording, releases the player, refreshes UI. It makes no direct camera control call. New REA parent `ev_d3e802b37d3b41f13835294ea26ae164372ba9f1753b2fa352d7c7cce088f5d8`, summary `ev_7fa626280318b2abecf3be0e627ebf223672638818950b5993539acd97861d6d`.

`refresh_player` checks foreground/running/loading flags and executes Check_Cam_Connectivity. It does not itself set audio state. New REA parent `ev_86150cb783e14c7fa3ddec35b79e8fdc949704e02a2171c608d7b5d3441fe175`, summary `ev_9ad63fdaa56dd0ed87303c30b6e67d7be6a802d1bb047ab7a93b5e4923912c8e`. The connectivity task was not newly decompiled in this bounded pass, so its complete downstream behavior is not asserted here.

Retained `PlayerFragment.onClick` source in `../speaker-debug-20261201/apk-callsite-evidence.json`, parent `ev_20be7c0c67aeab44e064f81ab00d9b72e1515609a321a02e0ad31ff95cef2013`, shows speaker/mute UI operations call `mMediaPlayer.setVolume(this.bMute ? 0 : 80)` locally. Those calls control Android playback volume; they are not writes to camera involume. The decompiler's surrounding conditions are unreliable, but the local call targets are explicit.

## Outcome and remaining unknowns

- No discrepancy was found in the mic UI1 -> raw55 mapping.
- No additional audio-enable parameter/request was found in the inspected ordinary camera-settings and player-creation methods.
- No C200-specific audio rule appears in those methods. Absence across the full APK is not claimed.
- SDP advertising AAC/8000/mono does not establish delivery of RTP audio packets. Java evidence cannot explain why FFmpeg receives no playable output after enabling the microphone.
- The APK plays the combined camera stream via LibVLC/TCP. It does not provide evidence that audio-only SETUP must work, nor establish the track order that LibVLC uses. A native RTSP interoperability difference, firmware capture/encoder restart behavior, or another firmware state remains unresolved by this scope.
- No further microphone-enable trial is implied or performed by this report.
