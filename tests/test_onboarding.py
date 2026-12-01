"""Offline protocol fixtures derived from APK/firmware, not live acceptance."""

import importlib.util
from pathlib import Path
import xml.etree.ElementTree as ET

import pytest

_SPEC = importlib.util.spec_from_file_location("onboarding_under_test", Path(__file__).parents[1] / "custom_components/iptime_cam/onboarding.py")
onboarding = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(onboarding)


def test_wireless_payload_matches_five_line_app_format():
    payload, key = onboarding.build_payload("lab_wifi", "example-only", "owner", "example123", "0042")
    assert payload == "lab_wifi\nexample-only\nowner\nexample123\n0042"
    assert key == "0042"


def test_wired_payload_preserves_two_empty_fields():
    assert onboarding.build_payload("", "", "owner", "example123", "0042")[0] == "\n\nowner\nexample123\n0042"


def test_firmware_byte_limit_accepts_132_rejects_133():
    # 32 + 64 + 1 + 27 + four separators + four key digits = 132 bytes.
    payload, _ = onboarding.build_payload("s" * 32, "w" * 64, "u", "p" * 27, "0001")
    assert len(payload.encode()) == 132
    with pytest.raises(ValueError, match="132-byte"):
        onboarding.build_payload("s" * 32, "w" * 64, "u", "p" * 28, "0001")


def test_ssid_limit_counts_utf8_bytes():
    onboarding.build_payload("가" * 10, "testpass", "owner", "example123", "0001")
    with pytest.raises(ValueError, match="32 UTF-8 bytes"):
        onboarding.build_payload("가" * 11, "testpass", "owner", "example123", "0001")


@pytest.mark.parametrize("bad", ["newline\nvalue", "carriage\rreturn", "null\0byte", "tab\tvalue"])
@pytest.mark.parametrize("field", ["ssid", "wifi_password", "username", "password"])
def test_control_characters_cannot_create_extra_fields(field, bad):
    args = dict(ssid="lab", wifi_password="example123", username="owner", password="example123", key="0001")
    args[field] = bad
    with pytest.raises(ValueError) as exc:
        onboarding.build_payload(**args)
    assert bad not in str(exc.value)


@pytest.mark.parametrize("key", ["0000", "0", "12345", "１２３４", "12\n3", 42])
def test_matching_key_format_and_firmware_zero_rule(key):
    with pytest.raises(ValueError, match="Matching key"):
        onboarding.build_payload("lab", "example123", "owner", "example123", key)


@pytest.mark.parametrize("username,password", [("", "validpass"), ("admin", "admin"), ("owner", "1234"), ("name@host", "validpass"), ("owner", "secret;value"), ("한글", "validpass")])
def test_account_validation(username, password):
    with pytest.raises(ValueError):
        onboarding.build_payload("lab", "example123", username, password, "0001")


def test_random_key_never_uses_firmware_rejected_zero(monkeypatch):
    monkeypatch.setattr(onboarding.secrets, "randbelow", lambda _: 0)
    assert onboarding.build_payload("", "", "owner", "example123")[1] == "0001"


def test_svg_is_local_and_does_not_embed_plaintext_payload():
    pytest.importorskip("segno")
    payload, _ = onboarding.build_payload("lab", "unique-test-secret", "owner", "example123", "0042")
    svg = onboarding.qr_svg(payload)
    root = ET.fromstring(svg)
    assert root.tag == "{http://www.w3.org/2000/svg}svg"
    assert "unique-test-secret" not in svg
    assert "<script" not in svg


def test_svg_revalidates_untrusted_payload():
    with pytest.raises(ValueError):
        onboarding.qr_svg("lab\nsecret\nowner\nexample123\n0001\nextra")
