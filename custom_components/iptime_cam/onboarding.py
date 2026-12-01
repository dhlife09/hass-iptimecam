"""Local QR provisioning derived from ipTIME CAM 1.78 and firmware 1.094.

The camera scans this QR; it contains credentials and must never be logged.
This module does not reset a camera, change Wi-Fi, or contact a remote service.
"""

from __future__ import annotations

from io import BytesIO
import re
import secrets

MAX_PAYLOAD_BYTES = 132
MAX_SSID_BYTES = 32
MAX_WIFI_PASSWORD_BYTES = 64
FORBIDDEN_ACCOUNT_CHARS = frozenset("+@%$&;|`><\"'/?*:\\")


def _field(value: str, label: str) -> bytes:
    if not isinstance(value, str):
        raise ValueError(f"{label} must be text")
    if any(ord(char) < 32 or ord(char) == 127 for char in value):
        raise ValueError(f"{label} contains an unsupported control character")
    try:
        return value.encode("utf-8", errors="strict")
    except UnicodeEncodeError:
        raise ValueError(f"{label} contains invalid Unicode") from None


def build_payload(
    ssid: str,
    wifi_password: str,
    username: str,
    password: str,
    key: str | None = None,
) -> tuple[str, str]:
    """Return (five-line payload, matching key) for optical camera provisioning.

    Empty SSID and Wi-Fi password select wired provisioning. The app's account
    restrictions are retained. Firmware rejects payloads >=133 UTF-8 bytes and
    a zero matching key, although the Android random generator can produce zero.
    """
    ssid_bytes = _field(ssid, "SSID")
    wifi_bytes = _field(wifi_password, "Wi-Fi password")
    _field(username, "Username")
    _field(password, "Password")
    if len(ssid_bytes) > MAX_SSID_BYTES:
        raise ValueError("SSID exceeds 32 UTF-8 bytes")
    if len(wifi_bytes) > MAX_WIFI_PASSWORD_BYTES:
        raise ValueError("Wi-Fi password exceeds 64 UTF-8 bytes")
    if not ssid and wifi_password:
        raise ValueError("Wired provisioning requires an empty Wi-Fi password")
    if not username:
        raise ValueError("Username is required")
    if len(password) < 5:
        raise ValueError("Password must contain at least 5 characters")
    for value, label in ((username, "Username"), (password, "Password")):
        if any(ord(char) >= 255 or char in FORBIDDEN_ACCOUNT_CHARS for char in value):
            raise ValueError(f"{label} contains a character rejected by the camera app")
    if username == "admin" and password == "admin":
        raise ValueError("The default admin/admin account cannot be provisioned")
    if key is None:
        key = f"{secrets.randbelow(9998) + 1:04d}"
    if not isinstance(key, str) or not re.fullmatch(r"[0-9]{4}", key) or int(key) == 0:
        raise ValueError("Matching key must be four ASCII digits and nonzero")
    payload = "\n".join((ssid, wifi_password, username, password, key))
    if len(payload.encode("utf-8")) > MAX_PAYLOAD_BYTES:
        raise ValueError("Combined QR payload exceeds the firmware's 132-byte limit")
    return payload, key


def qr_svg(payload: str) -> str:
    """Render validated UTF-8 QR data locally; no network request or persistence.

    Uses a standard QR (not Micro QR), low error correction as the Android
    generator's default, and the conventional four-module quiet zone.
    """
    if not isinstance(payload, str) or payload.count("\n") != 4:
        raise ValueError("QR payload must contain exactly five fields")
    validated, _ = build_payload(*payload.split("\n"))
    import segno

    code = segno.make(validated, error="L", mode="byte", encoding="utf-8",
                      eci=True, micro=False, boost_error=False)
    out = BytesIO()
    code.save(out, kind="svg", scale=8, border=4, xmldecl=False)
    return out.getvalue().decode("utf-8")
