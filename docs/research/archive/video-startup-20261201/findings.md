# HA video startup — 2026-12-01

## Final fix and verification

Further frontend inspection found HA's `_isLLHLSSupported()` returns false when more than two HLS players exist and the first ResourceTiming entry does not report `h2`. The user's voice-test card created a third player. All three actual Hls.js instances had lowLatencyMode=false before the fix despite the server advertising LL-HLS.

Added optional `show_video:false` to the custom card, preserving camera selection, PTZ, audio receive and speech controls. Added a regression test for no video helper/player creation and correct selected-device control targets. All 12 frontend tests and CI run 46648189338 passed for commit `2f9bf17`. Published and installed it through HACS. Changed exactly the duplicate custom card's show_video property; verified the rest of the serialized dashboard was unchanged. Both preload preferences remain true across HA restart.

The CDP new-document timing instrumentation produced missing custom-element registration on some subsequent reloads. Do not treat those instrumented fast first-frame measurements as proof of the complete dashboard. A final **ordinary page.reload without new-document injection** verified both cameras at readyState 4, 1920×1080 and 1280×720, two HLS players with lowLatencyMode=true, and the fully loaded controls-only card with two camera choices and recording enabled. Reload-to-this-observed-ready-condition was 514 ms. Playback latency reported by Hls.js was approximately 2.1 seconds for both. Evidence: `normal-load-final.json`. This is one warm reload result, not cold boot timing or a percentile. No unsupported Hls.js monkeypatch was installed.

The integration was installed and HA was restarted once to refresh its registered versioned frontend URL. The dashboard kept its other cards and the user-added control card. Earlier statements below saying no integration source changes describe the preliminary preload-only stage, not this final state.

## Preliminary preload-only measurements

Observed both cameras configured with `preload_stream=false` and using HA HLS. Media playlists advertise LL-HLS parts of approximately 1 second, target segment duration 6/7 seconds and 2-second part holdback. HA 2026.9.4 `HlsMasterPlaylistView.handle` waits for two segment entries (the final one may be incomplete) before returning the master playlist. This adds cold-start waiting even with LL-HLS enabled.

- Warm reload before changes: first rendered frames 5.039 seconds (C200), 6.126 seconds (C200E), measured by requestVideoFrameCallback from page navigation. This includes page/frontend initialization.
- After leaving camera view for 36 seconds with preload off: master playlist requests took 8.248/9.346 seconds. Frame instrumentation was not installed in that navigation, so do not report a measured cold first-frame time.
- Changed only HA per-camera `camera/update_prefs` preload_stream to true for both existing entities, preserving orientation.
- After another 36 seconds away from camera view: master requests took 46–58 milliseconds; first rendered frames 2.656 seconds (C200), 7.755 seconds (C200E). This is one observed comparison, not a latency percentile or a guarantee.
- Overview configuration remained byte-for-byte equivalent when JSON serialized before/after the preference change. The user's added custom card was preserved.

Preload keeps a source connection and in-memory stream processing active while nobody views it; it does not enable recording to disk. It reduces source startup, not all HLS/player buffering. C200E startup remains slower. No camera account, volume, PTZ, image quality, HA YAML, or integration source change was made.

The earlier 8–9 second master wait and later 2.7/7.8 second first-frame times measure different milestones and must not be presented as a direct full-load speedup comparison.
