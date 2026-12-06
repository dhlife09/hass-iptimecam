"""Local event parsing and pulse semantics, without live cameras or HA imports."""
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from custom_components.iptime_cam.client import CameraClient, CameraError
from custom_components.iptime_cam.motion import MotionTracker

OLD = "2026-12-06_10:00:00"
NEW = "2026-12-06_10:00:01"


async def test_read_events_uses_nonempty_full_history_cursor():
    client = SimpleNamespace(_get=AsyncMock(return_value={"meventlog": [
        {"mevent": NEW}, {"mevent": OLD}, {"mevent": NEW}, {"mevent": "null"},
    ]}))
    assert await CameraClient.motion_events(client) == (OLD, NEW)
    client._get.assert_awaited_once_with(tmenu="record_event", smenu="event",
                                       act="meventlog", lastlog="1970-01-01_00:00:00")


@pytest.mark.parametrize("rows", [[], [{"mevent": "null"}]])
async def test_no_event_sentinel_is_empty(rows):
    client = SimpleNamespace(_get=AsyncMock(return_value={"meventlog": rows}))
    assert await CameraClient.motion_events(client) == ()


@pytest.mark.parametrize("raw", [
    {}, {"meventlog": None}, {"meventlog": {}}, {"meventlog": [None]},
    {"meventlog": [{}]}, {"meventlog": [{"mevent": None}]},
    {"meventlog": [{"mevent": 123}]}, {"meventlog": [{"mevent": ""}]},
    {"meventlog": [{"mevent": "2026-02-30_10:00:00"}]},
    {"meventlog": [{"mevent": "2026-12-06_25:00:00"}]},
    {"meventlog": [{"mevent": "2026-1-06_10:00:00"}]},
    {"meventlog": [{"mevent": "2026-12-06_10:00:00,123"}]},
])
async def test_malformed_response_never_means_no_motion(raw):
    client = SimpleNamespace(_get=AsyncMock(return_value=raw))
    with pytest.raises(CameraError):
        await CameraClient.motion_events(client)


def test_history_is_only_a_baseline_and_duplicates_do_not_extend():
    tracker = MotionTracker()
    assert not tracker.update([OLD], 100)
    assert tracker.last_event is None
    assert tracker.update([OLD, NEW], 110)
    assert tracker.last_event == NEW
    assert tracker.expires_at == 140
    assert tracker.update([OLD, NEW], 139)
    assert not tracker.update([OLD, NEW], 140)


def test_new_occurrence_extends_active_pulse():
    tracker = MotionTracker()
    tracker.update([], 0)
    assert tracker.update([OLD], 1)
    assert tracker.update([OLD, NEW], 20)
    assert tracker.is_active(49)
    assert not tracker.is_active(50)


def test_reconnection_does_not_replay_missed_history():
    tracker = MotionTracker()
    tracker.update([], 0)
    tracker.update([OLD], 1)
    tracker.reset_baseline()
    assert not tracker.is_active(2)
    assert not tracker.update([OLD, NEW], 10)
    assert tracker.last_event == OLD


def test_camera_clock_rollback_still_detects_new_identifier():
    tracker = MotionTracker()
    tracker.update([NEW], 100)
    assert tracker.update([OLD, NEW], 101)
    assert tracker.last_event == OLD
    assert not tracker.update([OLD, NEW], 131)


def test_history_expiration_and_empty_response_do_not_trigger():
    tracker = MotionTracker()
    tracker.update([OLD, NEW], 0)
    assert not tracker.update([NEW], 10)
    assert not tracker.update([], 20)
    assert tracker.last_event is None
