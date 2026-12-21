# C200E audio continuity observation, 2026-12-02

User reports intermittent audio cuts, video comparatively better. Existing HA Overview inspected without changing camera settings or dashboard configuration. No media files saved.

- `hls-observation.json`: 45-second observation. C200E HLS: zero errors, waiting or stalled events; minimum buffer 1.05998 seconds; maximum latency 2.086339 seconds; decoded audio increased by 47,683 bytes; 52 buffered fragments; zero dropped video frames of 801. Two brief 1.05x catch-up periods occurred. Browser-to-HA fragment fetch times are not camera Wi-Fi measurements.
- Concurrent C200 capture was invalidated or failed: playlist-load errors and a reset decode counter make it unsuitable for a clean continuity claim. Do not extrapolate C200E findings to C200.
- `c200e-mp4-timestamps.json`: three completed segments, 141 audio samples spanning about 18.046 seconds, 8 kHz timebase. No positive audio fragment gaps; maximum overlap about 11ms. Audio sample durations range 98–158ms. This is container timestamp analysis, not an acoustic quality assessment or proof that input audio is continuous.
- Existing custom card's separate MP3 listener was inactive. Observation covers native HLS, not the independent MP3 endpoint or the user's device.

No reproduced defect justified changing buffering, transcoding, camera settings or HA code. Public documentation updated with the bounded result and the previously verified microphone-track refresh fix. Cause of user-reported intermittent cuts remains unconfirmed.
