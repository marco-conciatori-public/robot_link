"""Tests of robot_link.status_link: a Link reading a StatusServer, both on localhost. Run like test_protocol.py."""

import sys
import time
from pathlib import Path

# make the robot_link package importable when this file is run directly
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from robot_link import status_link  # noqa: E402

MESSAGE = 'test_status'


def wait_for(condition, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.02)
    return False


def start_server(build_status, interval=0.05):
    server = status_link.StatusServer('test_status_server', '127.0.0.1', 0, MESSAGE, build_status, interval)
    server.start()
    assert wait_for(lambda: server.bound_port() is not None)
    return server


def start_link(port, heartbeat_timeout=1.0):
    link = status_link.Link('test', '127.0.0.1', port, MESSAGE, heartbeat_timeout, retry_interval=0.05)
    link.start()
    return link


def test_a_link_gets_the_status_and_its_updates():
    server = start_server(lambda seq: {'seq': seq, 'threads': []})
    link = start_link(server.bound_port())
    assert wait_for(lambda: link.state() == status_link.STATE_OK)
    first = link.status()['seq']
    assert wait_for(lambda: link.status() is not None and link.status()['seq'] > first)


def test_a_status_that_fails_to_build_still_beats():
    # the client would otherwise read the program as down
    def broken(seq):
        raise RuntimeError('no snapshot')

    server = start_server(broken)
    link = start_link(server.bound_port())
    assert wait_for(lambda: link.state() == status_link.STATE_OK)
    assert 'seq' in link.status()


def test_several_clients_at_once():
    server = start_server(lambda seq: {'seq': seq})
    links = [start_link(server.bound_port()) for _ in range(3)]
    assert wait_for(lambda: all(link.state() == status_link.STATE_OK for link in links))


def test_nothing_listening_is_down():
    server = start_server(lambda seq: {'seq': seq})
    port = server.bound_port()
    server._socket.close()  # nothing accepts on it any more
    link = start_link(port)
    time.sleep(0.3)
    assert link.state() == status_link.STATE_DOWN and link.status() is None


if __name__ == '__main__':
    import pytest
    sys.exit(pytest.main([__file__, '-q']))
