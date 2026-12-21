# C200 microphone path audit — 2026-12-01

Scope: extracted official C200 1.094 firmware, existing Capstone MIPS disassembly; installed camera is 1.092, so static agreement is not a runtime proof for that exact build.

- Web `camera/camera_setup/lang/en.js` maps mic level 1 to 55, level 0 to mute, then 60..100 for 2..10.
- `iux_set.cgi` at 0x4055a8 reads `involume`; 0x405640 formats `/sbin/camctrl volume -o %d -i %d`; no extra input-enable CGI field in this inspected path.
- `Challenge::_Z10run_volumePc` at 0x625b00 handles the input-volume flag, writes enable=1, calls `AudioInSetVolume(0, volume, volume)`, then persists volume through `set_volume_conf`.
- `get_volume_conf` at 0x620d14 maps struct offset 8 to `sysset_in_volume`; offset 12 is the separate enable value.
- RTSP DESCRIBE at 0x528470 checks offset8 before advertising audio. Audio is `MP4A-LATM/8000/1`, with `profile-level-id=1;cpresent=0;config=40002b103fc0` (0x5286c8). C200E 1.094 advertises the same format.
- RTSP `OnCapture` at 0x5210c8..0x5210e0 checks nonzero input volume before forwarding eligible audio packets. This is not evidence that the hardware capture/encoder actually produced packets.
- The APK ordinary-settings branch agrees with this mapping and delegates playback to LibVLC RTSP/TCP; see `apk-mic-findings.md` for retained REA IDs and limits.

REA camctrl export identity: SHA256 `6de9ce376806f65f4602a0b4473c1874def2d82f67139cc9fb32c793025f799a`, parent `ev_932c79eb3de28807f6e4652ed26e7a96d5465f0a1dee7862b5467c62c686d25a`. Target-free export inventory identifies the artifact; the behavior above comes from the named disassembly/source locations, not from exports alone. Full session bundle: `rea-microphone-audit.json`.

## Live evidence and next diagnostic boundary

The metadata-only TCP probe passed synthetic Digest authentication, both SETUP tracks, RTP counts, and TEARDOWN. Muted C200 gave one H264 track and 213 packets during two seconds. With mic level1, both SETUP and PLAY returned200; five seconds yielded548 packets on negotiated video channel0 and zero on negotiated audio channel2. Full microphone test + restore took10.75sec, restored mic0 and all raw settings. Neither media content nor credentials were saved.

The first version counted only negotiated channel totals and first payload type. It did not retain all payload-type counts on unexpected channels; do not claim this proves no audio payload existed anywhere in the TCP stream. The next probe records all channel/payload-type pairs to test malformed routing too.

Restart API independently verified: web `camera/system_setup/js/main.js` uses `ApplyReboot` and a70sec wait; CGI0x40ae14..0x40ae74 calls `/sbin/camctrl reboot`. `ApplyInit` is a separate branch at0x40ae90 and is not used.
