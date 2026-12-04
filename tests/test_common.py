"""Tests of robot_link.common. Run like test_protocol.py."""

import sys
from pathlib import Path

# make the robot_link package importable when this file is run directly
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from robot_link import common  # noqa: E402


def test_root_disk_errors_shape():
    # None off Linux / ext4 (e.g. Windows), otherwise a whole count and a time only when there are errors
    result = common.root_disk_errors()
    if result is not None:
        assert isinstance(result['count'], int) and result['count'] >= 0
        assert (result['last_error_time'] is None) == (result['count'] == 0)
