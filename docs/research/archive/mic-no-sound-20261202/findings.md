# Microphone volume raised but HA video silent — 2026-12-02

Both camera microphone and speaker levels were 10 on refresh. Both preloaded HLS masters still advertised only H.264 (`avc1`), no AAC. New requests to the separate HA audio endpoint reached HTMLAudioElement readyState 4 without media errors for both cameras. Programmatic audio.play was rejected with NotAllowedError, so that specific check did not establish playback progression. No audio media was saved.

Cause: camera RTSP SDP omits audio at microphone volume zero. HA's long-lived preloaded session had opened while muted and did not renegotiate when microphone volume increased. A browser reload alone reused the same video-only HA stream.

Commit `ee3ac94` makes the camera entity detect only known mute/unmute transitions in coordinator updates and invoke HA Stream.update_source with the existing source. This fast restart preserves stream providers and sends a discontinuity. Positive-to-positive volume changes and missing settings reads do not cause extra reconnects; an unused stream is not started. Five HA regression cases and full CI run 46836261867 passed on both supported HA versions.

Installed through HACS and restarted HA once. Both fresh HLS masters then advertised `avc1.640029,mp4a.40.2`. Real transition regression temporarily set both microphones from 10 to 0, observed video-only playlists, restored both to 10, and observed AAC return without another HA restart. Both phases succeeded in 23.065 seconds total. Final volumes remained at 10; speaker volumes were not changed. Evidence: live-track-refresh.json.

After a normal browser reload both video elements were readyState 4 and showed positive decoded audio byte counters (710 and 453 bytes at observation). Both were still browser-muted, so the user must unmute the playback control or explicitly start the separate Listen action. This is separate from camera microphone volume. Low-latency HLS remained enabled. No camera reboot, PTZ move, or dashboard configuration change was performed.
