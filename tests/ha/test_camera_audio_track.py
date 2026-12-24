"""Microphone track changes must invalidate an already-open RTSP session."""
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

pytest.importorskip("homeassistant")

from homeassistant.helpers.update_coordinator import CoordinatorEntity
from custom_components.iptime_cam.camera import IpTimeCamera


@pytest.mark.parametrize("initial,volumes,restarts", [
    (0, [10, 10, 5, 0, 0], 2),
    (10, [9, 1, 0, 10], 2),
    (0, [None, 10], 1),
    (None, [10, 8], 0),
])
def test_audio_presence_change_reopens_existing_stream(initial, volumes, restarts):
    source = "rtsp://192.0.2.20:554/stream_ch00_0"
    client = Mock()
    client.stream_url.return_value = source
    camera = object.__new__(IpTimeCamera)
    camera.coordinator = SimpleNamespace(client=client, data={"settings": {}})
    camera.microphone_enabled = None if initial is None else initial > 0
    camera.stream = Mock()
    camera._webrtc_audio = Mock()
    with patch.object(CoordinatorEntity, "_handle_coordinator_update") as update:
        for volume in volumes:
            camera.coordinator.data["settings"] = {} if volume is None else {"microphone_volume": volume}
            camera._handle_coordinator_update()
        assert update.call_count == len(volumes)
    assert camera.stream.update_source.call_count == restarts
    for call in camera.stream.update_source.call_args_list:
        assert call.args == (source,)


def test_microphone_change_does_not_start_an_unused_camera_stream():
    camera = object.__new__(IpTimeCamera)
    camera.coordinator = SimpleNamespace(client=Mock(), data={"settings": {"microphone_volume": 10}})
    camera.microphone_enabled = False
    camera.stream = None
    camera._webrtc_audio = Mock()
    with patch.object(CoordinatorEntity, "_handle_coordinator_update"):
        camera._handle_coordinator_update()
    assert camera.stream is None
    camera.coordinator.client.stream_url.assert_not_called()
