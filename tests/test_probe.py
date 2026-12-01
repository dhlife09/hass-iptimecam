"""The report must not carry accounts, addresses, or cookies into shared output."""
import importlib.util
import json
from pathlib import Path

spec = importlib.util.spec_from_file_location("camera_probe", Path(__file__).parents[1] / "tools/probe_camera.py")
probe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(probe)


def test_report_redacts_unrecognized_fields():
    raw = {"SESSION": {"session_id": "private-cookie"}, "NETINFO": {"HostName": "private-host"},
           "HWMAC": {"wlan": "private-mac"}, "ACCOUNT": {"passwd": "private-password"},
           "CAMINFO": {"Model": "c200", "Firmware": "1.092", "secret": "private-field"},
           "VOLUME": {"involume": "75", "outvolume": "0"}, "PTZ": "none"}
    report = probe.sanitize(raw)
    assert "private-" not in json.dumps(report)
    assert report["CAMINFO"] == {"Model": "c200", "Firmware": "1.092"}
    assert report["VOLUME"]["involume"] == "75"
    assert report["PTZ"] == "none"


def test_report_rejects_nested_values_in_known_fields():
    assert probe.sanitize({"CAMINFO": {"Model": {"password": "secret"}}})["CAMINFO"] == {}
