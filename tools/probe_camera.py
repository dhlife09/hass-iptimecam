#!/usr/bin/env python3
"""Read-only camera compatibility report. Python standard library only.

Credentials are entered locally, not arguments. Output excludes session cookies,
addresses, MACs, hostnames, and account data. Does not move/configure the camera.
"""
import argparse
from getpass import getpass
import http.client
import json
from urllib.parse import urlencode

MAX_BYTES = 1024 * 1024
SAFE_SECTIONS = {
    "STREAM": {"MainResolution", "MainBitrate", "MainFrame", "SubResolution", "SubBitrate", "SubFrame"},
    "OSD": {"DateLoc", "DateShow", "TitleLoc", "TitleShow"},
    "IR": {"Vision", "Sens", "SHour", "SMin", "EHour", "EMin"},
    "VOLUME": {"outvolume", "involume"}, "VIDEOMODE": {"mode"},
    "VIDEOATTRIBUTE": {"brightness", "contrast", "saturation", "sharpness", "dehaze"},
    "PTZ": {"Cur_x", "Cur_y", "Max_x", "Max_y", "Startpoint"},
    "CAMINFO": {"Model", "Firmware"},
}


def sanitize(data):
    """Keep only known camera settings, never values of arbitrary fields."""
    if not isinstance(data, dict):
        return {"shape": type(data).__name__}
    result = {"sections": sorted(data)}
    for section, allowed in SAFE_SECTIONS.items():
        if section not in data:
            continue
        value = data[section]
        if value == "none":
            result[section] = "none"
        elif isinstance(value, dict):
            result[section] = {key: value[key] for key in sorted(allowed & value.keys())
                               if isinstance(value[key], (str, int, float, bool)) and len(str(value[key])) <= 128}
    return result


def request(host, port, path, token=None, form=None):
    connection = http.client.HTTPConnection(host, port, timeout=15)
    headers = {"Referer": f"http://{host}:{port}{path}"}
    if token:
        headers["Cookie"] = f"efm_session_id={token}"
    body = None
    if form:
        body = urlencode(form)
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    try:
        connection.request("POST" if form else "GET", path, body=body, headers=headers)
        response = connection.getresponse()
        raw = response.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES or response.status != 200:
            raise ValueError("Camera returned an invalid response")
        return raw.decode("utf-8").strip()
    finally:
        connection.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("host", help="Camera or Tailscale proxy host")
    parser.add_argument("--port", type=int, default=80, help="HTTP control port")
    args = parser.parse_args()
    if not 1 <= args.port <= 65535 or any(c in args.host for c in "/@?#\r\n"):
        parser.error("Enter a hostname/IP and a valid HTTP port")
    try:
        base_path = "/cgi/iux_get.cgi?tmenu=base&smenu=main"
        base = json.loads(request(args.host, args.port, base_path))
        if str(base.get("SESSION", {}).get("use_captcha")) != "0":
            print(json.dumps({"status": "captcha_or_unsupported_login", "base": sanitize(base)}, indent=2))
            return 2
        username = input("Camera username (local only): ")
        password = getpass("Camera password (hidden, local only): ")
        token = request(args.host, args.port, "/login_handler.cgi", form={
            "act": "session_id", "captcha_on": "0", "username": username, "passwd": password,
        })
        password = ""
        import re
        if token.lower() in {"fail", "error", "false", "none", "null"} or not re.fullmatch(r"[A-Za-z0-9._~+/-]{1,512}={0,2}", token):
            print('{"status":"login_failed"}')
            return 2
        report = {"status": "read_only_report", "base": sanitize(base)}
        for name, query in {
            "camera_info": "tmenu=app&smenu=apply&act=caminfo",
            "settings": "tmenu=camera&smenu=camera_setup&act=config",
            "ptz": "tmenu=player&smenu=live&act=ptz",
        }.items():
            raw = request(args.host, args.port, "/cgi/iux_get.cgi?" + query, token)
            if "//session_timeout" in raw:
                report[name] = {"error": "session_timeout"}
            elif raw == "none":
                report[name] = "none"
            else:
                try:
                    report[name] = sanitize(json.loads(raw))
                except ValueError:
                    report[name] = {"error": "non_json_response"}
        print(json.dumps(report, ensure_ascii=True, indent=2))
        return 0
    except (OSError, ValueError, http.client.HTTPException):
        print('{"status":"connection_or_protocol_error"}')
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
