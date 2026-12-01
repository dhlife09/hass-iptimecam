# Local discovery and QR provisioning

## Home Assistant setup screens

Open Settings → Devices & services → Add integration → ipTIME Camera Local.
Choose local discovery when HA is on the camera LAN, the remote network helper
when discovery must run elsewhere, or manual entry when the address is known.
The helper returns device metadata only; it is not a video or control proxy.
The user supplies whatever routing or connectivity their deployment needs.

Choose **Connect a new camera with QR** to enter the Wi-Fi and new camera
credentials and show the code inside the native setup dialog. The same flow is
available from an existing camera's integration options. It creates no dummy
camera entry. The authenticated, owner-bound image is kept only in memory and
is removed on completion, cancellation, or after five minutes.

The APK generates a QR code which the camera lens reads. Its five UTF-8 lines
contain Wi-Fi SSID, Wi-Fi password, the new camera username and password, and a
four-digit matching key. Wired provisioning uses two empty first lines. The
same app flow covers C200 and C200E. Firmware 1.094 rejects QR payloads of 133
bytes or more and a zero matching key; this integration validates those limits.
The generator also preserves the app's account-character restrictions. QR data
contains credentials, so it is generated locally without a remote QR service.
Do not save the generated QR to a public dashboard or include it in diagnostics.

The integration does not automatically reset cameras. QR provisioning requires
the camera to be in its existing setup mode, and someone to display the code
in front of its lens. Network connectivity alone cannot perform that physical step.

After provisioning, the app searches `239.255.255.250:3702` with WS-Discovery.
The random QR key matches a value returned in the camera's discovery response.
Both legacy `EfmInfo` fields and newer ONVIF scope attributes are supported.
Discovery verifies the advertised model is ipTIME but is not device
authentication; normal camera login must confirm it before setup completes.

## Cameras on the HA LAN

Use `await discover(timeout=5, interface="0.0.0.0")`. On a multihomed host,
select the IPv4 address of the camera-side network explicitly. The result is a
list of dictionaries containing `host`, `http_port`, `model`, `name`, `serial`,
and `default_admin` (0, 1, or `None` if not advertised).

## Cameras on a remote LAN

TCP port proxies do not forward WS-Discovery multicast. Either
enter a known camera address manually, or run the optional helper on a host on the camera LAN.
This helper only searches; it cannot change camera settings. It does not proxy video or control traffic. HA still needs a route or proxy
to the camera endpoints selected during registration.

Copy this repository to the helper host. Create a private bearer-token file locally:

```sh
mkdir -p ~/.config/iptime-cam
chmod 700 ~/.config/iptime-cam
python3 -c 'import pathlib,secrets; p=pathlib.Path.home()/".config/iptime-cam/discovery-token"; p.write_text(secrets.token_urlsafe(32)); p.chmod(0o600)'
```

Start the helper from the repository. Replace the placeholders with the
listener and camera-facing interface addresses of your helper host:

```sh
python3 tools/discovery_bridge.py \
  --listen LISTENER_IP --port LISTENER_PORT \
  --interface CAMERA_LAN_INTERFACE_IP \
  --token-file ~/.config/iptime-cam/discovery-token
```

`--listen` must be an explicit private or shared-address-space IPv4 address; `0.0.0.0`
and public addresses are refused. `--interface` selects the camera-facing
network interface on the helper host. The process
requires no root privileges and stops with Ctrl+C. Automatic service installation
is outside this helper; existing camera proxies are unaffected.

The HTTP contract is:

```text
GET /discover
Authorization: Bearer <token from the private file>

200 {"devices":[{"host":"192.0.2.20","http_port":80,
     "model":"ipTIME C200","name":"Camera","serial":"0042","default_admin":0}]}
401 {"error":"unauthorized"}
503 {"error":"discovery_unavailable"}
```

Use the private URL and token in HA. The Python helper API is
`await discover_via_bridge(session, bridge_url, token)` with
an aiohttp session. It accepts literal private or shared-address-space IPv4 addresses,
rejects redirects, and validates a bounded response. HTTPS certificate validation
is normal when an HTTPS endpoint is used; this standalone helper itself serves
HTTP. Use a trusted private connection or place it behind an HTTPS reverse
proxy, and restrict access to the intended HA peer.

The returned host is the camera's LAN address. A remote HA still needs the
existing reachable HTTP/RTSP proxy addresses or a separately configured subnet
route; discovery does not install routes or dynamically create proxy ports.

## Verification boundary

Tests use synthetic XML fixtures derived from the inspected app's element and
scope names, plus offline firmware-derived QR limits. They are not captured
responses or proof that provisioning succeeds on an actual camera. Initial
setup with camera WAN access disabled and each installed firmware needs a
controlled physical test before claiming complete local onboarding support.
