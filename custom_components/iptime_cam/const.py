"""Constants for local ipTIME cameras."""

DOMAIN = "iptime_cam"
PLATFORMS = ["camera", "button", "number", "select", "binary_sensor"]
CARD_URL = "/iptime_cam/iptime-camera-card.js"
MAX_VOICE_BYTES = 160_000  # 10 seconds, mono PCM16LE at 8000 Hz
