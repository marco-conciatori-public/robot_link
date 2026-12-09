"""Tests of robot_link.thread_health. Run like test_protocol.py."""

import sys
import json
import threading
from pathlib import Path

# make the robot_link package importable when this file is run directly
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from robot_link import thread_health  # noqa: E402


def make_registry(**config):
    return thread_health.ThreadHealthRegistry(config=dict(thread_health._FALLBACK_CONFIG, **config))


def run_in_thread(name, target):
    thread = threading.Thread(target=target, name=name)
    thread.start()
    thread.join()


def rows_by_name(registry):
    return {row['name']: row for row in registry.snapshot()}


def test_a_beating_thread_is_ok():
    registry = make_registry()
    registry.beat(name='loop')
    row = rows_by_name(registry)['loop']
    assert row['state'] == thread_health.STATE_OK and row['beat_count'] == 1


def test_silence_past_the_thresholds_warns_then_errors():
    registry = make_registry(threads={'loop': {'warn_after': 5, 'error_after': 15}})
    entry = registry.register(name='loop')
    entry.last_beat -= 6
    assert rows_by_name(registry)['loop']['state'] == thread_health.STATE_WARNING
    entry.last_beat -= 10
    assert rows_by_name(registry)['loop']['state'] == thread_health.STATE_ERROR


def test_a_thread_that_dies_is_an_error_unless_it_said_it_was_done():
    registry = make_registry()
    run_in_thread('crashed', lambda: registry.record_exception(ValueError('boom')))
    run_in_thread('finished', lambda: registry.mark_stopped(reason='no screen'))
    rows = rows_by_name(registry)
    assert rows['crashed']['state'] == thread_health.STATE_ERROR and 'boom' in rows['crashed']['reason']
    assert rows['finished']['state'] == thread_health.STATE_STOPPED and rows['finished']['reason'] == 'no screen'


def test_a_recent_exception_warns():
    registry = make_registry()
    registry.record_exception(OSError('link down'), message='Send failed', name='sender')
    row = rows_by_name(registry)['sender']
    assert row['state'] == thread_health.STATE_WARNING and row['last_error'] == 'Send failed: OSError: link down'


def test_configure_also_reaches_the_threads_already_registered(tmp_path):
    # a thread may register before its program has read the thresholds
    registry = make_registry()
    entry = registry.register(name='loop')
    entry.last_beat -= 20
    assert rows_by_name(registry)['loop']['state'] == thread_health.STATE_OK  # silence never counts by default
    config_file = tmp_path / 'thread_health.yaml'
    config_file.write_text('threads:\n  loop:\n    warn_after: 5\n    error_after: 15\n')
    registry.apply_config(thread_health.load_config(str(config_file)))
    assert rows_by_name(registry)['loop']['state'] == thread_health.STATE_ERROR


def test_an_unreadable_config_falls_back_to_the_defaults(tmp_path):
    config = thread_health.load_config(str(tmp_path / 'missing.yaml'))
    assert config['default_warn_after'] is None and config['threads'] == {}


def test_snapshot_and_summary_are_json_shaped():
    registry = make_registry()
    registry.beat(name='a')
    registry.record_exception(RuntimeError('x'), name='b')
    json.dumps(registry.snapshot())
    assert registry.summary() == {'ok': 1, 'warning': 1, 'error': 0, 'stopped': 0}


if __name__ == '__main__':
    import pytest
    sys.exit(pytest.main([__file__, '-q']))
