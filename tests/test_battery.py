"""Tests of robot_link.battery. Run like test_protocol.py."""

import sys
from pathlib import Path

# make the robot_link package importable when this file is run directly
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from robot_link.battery import BatteryGauge, lipo_percent  # noqa: E402


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def make_gauge(**kwargs):
    clock = Clock()
    return BatteryGauge(**dict(dict(cells=2, clock=clock), **kwargs)), clock


def feed(gauge, clock, voltage, seconds, loaded=False, per_second=10):
    """`seconds` seconds of readings at `voltage`, per_second of them each second."""
    for _ in range(int(seconds * per_second)):
        gauge.add(voltage, loaded=loaded)
        clock.now += 1 / per_second


# ---------------------------------------------------------------------- the curve

def test_full_and_empty():
    assert lipo_percent(8.4, cells=2) == 100
    assert lipo_percent(8.6, cells=2) == 100
    assert lipo_percent(6.54, cells=2) == 0
    assert lipo_percent(6.0, cells=2) == 0


def test_the_flat_middle_is_lower_than_a_straight_line():
    # the straight line from 6.6 to 8.4 V the robot used before gave 50% and 22%
    assert abs(lipo_percent(7.5, cells=2) - 25) < 0.01
    assert lipo_percent(7.0, cells=2) < 5


def test_interpolates_between_points():
    assert abs(lipo_percent(2 * 3.86, cells=2) - 57.5) < 0.01  # halfway from 3.85 V (55%) to 3.87 V (60%)


def test_cells_scale_the_voltage():
    assert lipo_percent(12.6, cells=3) == 100
    assert abs(lipo_percent(3 * 3.84, cells=3) - 50) < 0.01


# ---------------------------------------------------------------------- the gauge

def test_unknown_before_any_reading_and_zero_readings_are_ignored():
    gauge, clock = make_gauge()
    assert gauge.read() == (None, None)
    gauge.add(0.0)
    gauge.add(None)
    assert gauge.read() == (None, None)


def test_first_reading_is_shown_at_once():
    gauge, clock = make_gauge()
    gauge.add(7.68)
    voltage, percent = gauge.read()
    assert abs(voltage - 7.68) < 1e-9 and percent == 50


def test_averages_the_steps_of_a_wobbling_reading():
    gauge, clock = make_gauge()
    for _ in range(300):
        gauge.add(7.6)
        gauge.add(7.7)
        clock.now += 0.1
    assert abs(gauge.read()[0] - 7.65) < 1e-6


def test_old_readings_leave_the_window():
    gauge, clock = make_gauge(window=60)
    feed(gauge, clock, 8.0, 60)
    feed(gauge, clock, 7.6, 61)
    assert abs(gauge.read()[0] - 7.6) < 1e-6


def test_unknown_when_the_readings_stop():
    gauge, clock = make_gauge(window=60)
    feed(gauge, clock, 7.6, 5)
    clock.now += 61
    assert gauge.read() == (None, None)


def test_loaded_readings_and_the_settle_time_are_left_out():
    gauge, clock = make_gauge(window=60, settle_time=10)
    feed(gauge, clock, 7.8, 20)
    feed(gauge, clock, 7.2, 5, loaded=True)
    feed(gauge, clock, 7.5, 9)  # recovering
    assert abs(gauge.read()[0] - 7.8) < 1e-6
    feed(gauge, clock, 7.7, 2)  # at rest again
    assert 7.7 < gauge.read()[0] < 7.8


def test_a_second_with_both_keeps_its_rest_readings():
    gauge, clock = make_gauge()
    gauge.add(7.8)
    clock.now += 0.1
    gauge.add(7.2, loaded=True)
    assert gauge.read()[0] == 7.8


def test_a_long_drive_holds_the_last_rest_voltage_then_shows_the_loaded_one():
    gauge, clock = make_gauge(window=60, settle_time=10, max_hold=300)
    feed(gauge, clock, 7.8, 30)
    feed(gauge, clock, 7.3, 200, loaded=True)
    assert abs(gauge.read()[0] - 7.8) < 1e-6
    feed(gauge, clock, 7.3, 120, loaded=True)  # the last rest reading is now over 300 s old
    assert abs(gauge.read()[0] - 7.3) < 1e-6


def test_only_loaded_readings_since_the_start():
    gauge, clock = make_gauge()
    feed(gauge, clock, 7.4, 3, loaded=True)
    assert abs(gauge.read()[0] - 7.4) < 1e-6


def test_percentage_in_steps_with_hysteresis():
    gauge, clock = make_gauge(window=1, percent_step=5, hysteresis=0.25)

    def shown_at(voltage):
        clock.now += 2  # the previous reading leaves the 1 s window
        gauge.add(voltage)
        return gauge.read()[1]

    # between 3.82 V (45%) and 3.84 V (50%) a cell gains 1% every 4 mV
    assert shown_at(2 * 3.84) == 50
    assert shown_at(2 * 3.828) == 50  # 47%: plain rounding would say 45
    assert shown_at(2 * 3.826) == 50  # 46.5%: just short of 50 - 3.75
    assert shown_at(2 * 3.824) == 45  # 46%
    assert shown_at(2 * 3.832) == 45  # back up to 48%: not past 45 + 3.75
    assert shown_at(2 * 3.836) == 50  # 49%


def test_no_hysteresis_is_plain_rounding():
    gauge, clock = make_gauge(window=1, percent_step=5, hysteresis=0)
    gauge.add(2 * 3.834)  # 48.5%
    assert gauge.read()[1] == 50
    clock.now += 2
    gauge.add(2 * 3.828)  # 47%
    assert gauge.read()[1] == 45


def test_full_shows_100():
    gauge, clock = make_gauge(percent_step=5)
    gauge.add(8.4)
    assert gauge.read() == (8.4, 100)


def test_a_restart_after_unknown_shows_the_new_value_at_once():
    gauge, clock = make_gauge(window=60)
    feed(gauge, clock, 7.68, 5)
    assert gauge.read()[1] == 50
    clock.now += 100
    assert gauge.read() == (None, None)
    gauge.add(2 * 3.828)  # 47%: still 50 if the hysteresis remembered the 50 shown before
    assert gauge.read()[1] == 45


if __name__ == '__main__':
    import pytest
    sys.exit(pytest.main([__file__, '-q']))
