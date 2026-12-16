"""
Battery charge from its voltage, for the batteries of both boards: the RDK X3's 2S LiPo, which the motor board
reads, and later the Jetson's 3S LiPo (an INA219, see the voice repo's docs/TODO.txt).

lipo_percent(voltage, cells)
    The charge of a LiPo pack from its voltage at rest, by the per-cell table LIPO_CURVE. A LiPo's voltage is almost
    flat through the middle of its charge and falls fast near the end, so the straight line from empty to full the
    robot used until 2026-12 showed 50% at 7.5 V on the 2S pack, where about 25% is left, and 22% at 7.0 V, where it
    is almost empty.

BatteryGauge
    Turns a stream of voltage readings into a voltage and a percentage fit to show:
    - the readings are averaged per second, then over the last `window` seconds: with a reader in 0.1 V steps (the
      motor board's), the average falls between two steps when the reading wobbles;
    - readings under load (the caller says which: on the RDK X3, the wheels turning) are left out, and so are those
      of the next `settle_time` seconds, while the voltage recovers. When the window holds only loaded readings (a
      long drive), the last voltage at rest is kept for up to `max_hold` seconds, then the loaded readings are used;
    - the percentage moves in steps of `percent_step`, and only once the charge is `hysteresis` of a step past the
      middle between two steps, so it does not flicker between them;
    - no reading for `window` seconds: unknown (None), the reader has stopped.

Thread-safe: add() runs on the reader's thread (the RDK X3's serial receive thread, a report every few tens of ms),
read() on the threads that show the charge.
"""

import math
import time
import threading
from collections import deque
from typing import Optional, Tuple

# LiPo cell voltage at rest -> charge (%), the table usually quoted for RC LiPos. Approximate: the real curve also
# depends on the cell, its age, its temperature and the load.
LIPO_CURVE = (
    (3.27, 0), (3.61, 5), (3.69, 10), (3.71, 15), (3.73, 20), (3.75, 25), (3.77, 30), (3.79, 35), (3.80, 40),
    (3.82, 45), (3.84, 50), (3.85, 55), (3.87, 60), (3.91, 65), (3.95, 70), (3.98, 75), (4.02, 80), (4.08, 85),
    (4.11, 90), (4.15, 95), (4.20, 100),
)

# seconds of readings averaged into one value before the window average
_BUCKET = 1.0


def lipo_percent(voltage: float, cells: int) -> float:
    """The charge (0-100) of a LiPo pack of `cells` cells in series at `voltage` volts at rest, interpolated in
    LIPO_CURVE."""
    cell = voltage / cells
    if cell <= LIPO_CURVE[0][0]:
        return 0.0
    for (low_volts, low_percent), (high_volts, high_percent) in zip(LIPO_CURVE, LIPO_CURVE[1:]):
        if cell <= high_volts:
            return low_percent + (cell - low_volts) / (high_volts - low_volts) * (high_percent - low_percent)
    return 100.0


class BatteryGauge:
    def __init__(self, cells: int, window: float = 60.0, settle_time: float = 10.0, max_hold: float = 300.0,
                 percent_step: int = 5, hysteresis: float = 0.25, clock=time.monotonic):
        assert cells >= 1, f'cells must be at least 1, not {cells}'
        assert window > 0 and settle_time >= 0 and max_hold >= 0, 'window > 0, settle_time and max_hold >= 0'
        assert 1 <= percent_step <= 100, f'percent_step must be in 1-100, not {percent_step}'
        assert 0 <= hysteresis < 0.5, f'hysteresis must be in [0, 0.5), not {hysteresis}'
        self.cells = cells
        self.window = window
        self.settle_time = settle_time
        self.max_hold = max_hold
        self.percent_step = percent_step
        self.hysteresis = hysteresis
        self._clock = clock
        self._lock = threading.Lock()
        # closed buckets, oldest first: (start time, mean voltage at rest, mean voltage loaded), None without readings
        self._buckets = deque()
        # the bucket being filled: [start time, sum at rest, count at rest, sum loaded, count loaded]
        self._open = None
        self._last_load = None  # clock time of the last loaded reading
        self._shown = None  # the percentage read() last gave

    def add(self, voltage: float, loaded: bool = False) -> None:
        """One reading, in volts; loaded: taken under load (the voltage dips). Readings <= 0 are ignored: the motor
        board reports 0 until its first report."""
        if voltage is None or voltage <= 0:
            return
        now = self._clock()
        with self._lock:
            if loaded:
                self._last_load = now
            at_rest = self._last_load is None or now - self._last_load >= self.settle_time
            bucket = self._open
            if bucket is not None and now - bucket[0] >= _BUCKET:
                self._buckets.append(_closed(bucket))
                bucket = None
            if bucket is None:
                self._open = bucket = [now, 0.0, 0, 0.0, 0]
            index = 1 if at_rest else 3
            bucket[index] += voltage
            bucket[index + 1] += 1
            # what _voltage() may still need: the window, and the window before the oldest rest value it may hold
            while self._buckets and now - self._buckets[0][0] > self.max_hold + self.window:
                self._buckets.popleft()

    def read(self) -> Tuple[Optional[float], Optional[int]]:
        """(voltage in volts, percentage 0-100 in steps of percent_step), (None, None) when unknown."""
        now = self._clock()
        with self._lock:
            voltage = self._voltage(now)
            if voltage is None:
                self._shown = None
                return None, None
            charge = lipo_percent(voltage, self.cells)
            step = self.percent_step
            if self._shown is None or abs(charge - self._shown) >= step * (0.5 + self.hysteresis):
                self._shown = min(100, int(math.floor(charge / step + 0.5)) * step)
            return voltage, self._shown

    def _voltage(self, now: float) -> Optional[float]:
        buckets = list(self._buckets)
        if self._open is not None:
            buckets.append(_closed(self._open))
        recent = [bucket for bucket in buckets if now - bucket[0] <= self.window]
        if not recent:
            return None
        at_rest = [bucket[1] for bucket in recent if bucket[1] is not None]
        if at_rest:
            return _mean(at_rest)
        # only loaded readings lately: the last voltage at rest, while it is not too old
        held = [bucket for bucket in buckets if bucket[1] is not None and now - bucket[0] <= self.max_hold]
        if held:
            last = held[-1][0]
            return _mean([bucket[1] for bucket in held if last - bucket[0] <= self.window])
        return _mean([bucket[2] for bucket in recent])


def _closed(bucket) -> tuple:
    """(start time, mean at rest, mean loaded) of an open bucket, a mean None where it has no readings."""
    start, rest_sum, rest_count, load_sum, load_count = bucket
    return (start, rest_sum / rest_count if rest_count else None, load_sum / load_count if load_count else None)


def _mean(values) -> float:
    return sum(values) / len(values)
