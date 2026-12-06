"""Conservative, read-only verification from one window's power samples."""

from enum import Enum, auto

from charge_control import PowerReading, Thresholds


POLL_SECONDS = 5
MAX_GAP_SECONDS = POLL_SECONDS * 1.5
STOPPED_STATES = ('Not charging', 'Full')


class Status(Enum):
    NO_SETTING = auto()
    CHANGED = auto()
    DISABLED = auto()
    UNAVAILABLE = auto()
    UNPLUGGED = auto()
    WAITING = auto()
    WATCHING = auto()
    STOPPED = auto()
    OVERSHOT = auto()


class Observation:
    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self._pair: Thresholds | None = None
        self._last_poll: float | None = None
        self._saw_charge_below = False
        self._stop_count = 0
        self._overshoot_count = 0
        self._verdict: Status | None = None

    def update(
        self, now: float, expected: Thresholds | None, actual: Thresholds | None,
        power: PowerReading, *, count: bool = True,
    ) -> Status:
        if expected is None:
            invalid = Status.NO_SETTING
        elif actual is None:
            invalid = Status.UNAVAILABLE
        elif actual != expected:
            invalid = Status.CHANGED
        elif expected[1] == 100:
            invalid = Status.DISABLED
        elif power.online is False:
            invalid = Status.UNPLUGGED
        elif power.online is None or power.capacity is None or (
            power.status != 'Charging' and power.status not in STOPPED_STATES
        ):
            invalid = Status.UNAVAILABLE
        else:
            invalid = None
        if invalid is not None:
            self.reset()
            return invalid

        if self._pair != expected or (
            self._last_poll is not None and now - self._last_poll > MAX_GAP_SECONDS
        ):
            self.reset()
            self._pair = expected

        assert expected is not None and power.capacity is not None
        target = expected[1]
        charging = power.status == 'Charging'
        # A natural stop at full charge cannot validate a 99% limit.
        near_stop = not charging and power.capacity < 100 and abs(power.capacity - target) <= 1
        overcharging = charging and power.capacity >= target + 2

        # Manual refreshes never add evidence, but may break a contradicted streak.
        if not near_stop:
            self._stop_count = 0
        if not overcharging:
            self._overshoot_count = 0
        if not charging and not near_stop:
            self._saw_charge_below = False
        if count and (self._last_poll is None or now > self._last_poll):
            self._last_poll = now
            if charging and power.capacity < target:
                self._saw_charge_below = True
            if near_stop and self._saw_charge_below:
                self._stop_count += 1
            if overcharging:
                self._overshoot_count += 1
            if self._overshoot_count >= 2:
                self._verdict = Status.OVERSHOT
            elif self._stop_count >= 2 and self._verdict is None:
                self._verdict = Status.STOPPED

        return self._verdict or (Status.WATCHING if self._saw_charge_below else Status.WAITING)
