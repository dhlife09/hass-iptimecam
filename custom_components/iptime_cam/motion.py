"""Turn new camera log occurrences into a bounded recent-motion pulse.

The log provides occurrences, not a continuous motion state or an end event.
Camera timestamps are identifiers only; elapsed time uses the caller's monotonic
clock so camera timezone/NTP changes cannot prolong the pulse.
"""
from collections.abc import Iterable

MOTION_HOLD_SECONDS = 30


class MotionTracker:
    """Suppress old history on startup/reconnection and deduplicate polling."""

    def __init__(self):
        self._known: set[str] | None = None
        self.expires_at: float | None = None
        self.last_event: str | None = None

    def reset_baseline(self) -> None:
        """Make the next successful read a baseline, without replaying an outage."""
        self._known = None
        self.expires_at = None

    def is_active(self, monotonic_now: float) -> bool:
        return self.expires_at is not None and monotonic_now < self.expires_at

    def update(self, events: Iterable[str], monotonic_now: float) -> bool:
        current = set(events)
        if self._known is not None and (new := current - self._known):
            self.last_event = max(new)
            self.expires_at = monotonic_now + MOTION_HOLD_SECONDS
        self._known = current
        return self.is_active(monotonic_now)
