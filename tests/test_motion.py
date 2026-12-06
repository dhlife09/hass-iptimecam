"""Official detection toggle form and confirmation, using synthetic HTTP."""
# ruff: noqa: F811
import pytest
from custom_components.iptime_cam.client import CameraError
from test_client import camera_server  # noqa: F401


async def test_toggle_preserves_regions_and_reads_back(camera_server):
    client, state, _ = camera_server
    for enabled in (True, False):
        await client.set_motion_detection(enabled)
        assert (await client.motion_settings())["enabled"] is enabled
        assert state["writes"][-1] == {
            "tmenu": "record_event", "smenu": "event", "service_name": "ApplyMdBlock",
            "Run": "start" if enabled else "stop",
        }
        assert state["motion"]["EBLOCK"] == "100,000"


async def test_enable_requires_existing_region(camera_server):
    client, state, _ = camera_server
    state["motion"] = {"RUN": "0", "EBLOCK": "000,000"}
    with pytest.raises(CameraError, match="region"):
        await client.set_motion_detection(True)
    assert not state["writes"]
    await client.set_motion_detection(False)


async def test_success_response_without_change_is_failure(camera_server):
    client, state, _ = camera_server
    state["ignore_motion"] = True
    with pytest.raises(CameraError, match="did not apply"):
        await client.set_motion_detection(True)


async def test_unknown_schema_does_not_write(camera_server):
    client, state, _ = camera_server
    state["motion"] = {}
    with pytest.raises(CameraError, match="unavailable"):
        await client.set_motion_detection(True)
    assert not state["writes"]
