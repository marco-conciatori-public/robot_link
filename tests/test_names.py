"""
Tests of the message names in robot_link.panel and robot_link.drafting. Run like test_protocol.py.

A command constant left out of its list would be refused as unknown by the side that receives it, and the
RDK X3's panel server refuses to start when a listed panel command has no handler, so the lists matter.
"""

import sys
from pathlib import Path

# make the robot_link package importable when this file is run directly
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from robot_link import drafting, panel  # noqa: E402


def _values(module, prefix):
    return [value for name, value in vars(module).items() if name.startswith(prefix)]


def test_every_panel_command_is_listed():
    assert sorted(_values(panel, 'CMD_')) == sorted(panel.COMMANDS)
    assert sorted(_values(panel, 'SUP_CMD_')) == sorted(panel.SUPERVISOR_COMMANDS)


def test_every_drafting_command_is_listed():
    assert sorted(_values(drafting, 'CMD_')) == sorted(drafting.RDK_X3_TO_JETSON)


def test_names_are_unique_within_a_list():
    for names in (panel.COMMANDS, panel.SUPERVISOR_COMMANDS, drafting.RDK_X3_TO_JETSON):
        assert len(set(names)) == len(names)


def test_draft_states_are_distinct():
    assert len(set(_values(panel, 'DRAFT_'))) == 4


def test_the_drafting_sub_mode_is_named_once():
    # the RDK X3 checks the sub-mode by the panel's name before it forwards a look (drafting.CMD_DRAFT_LOOK)
    assert panel.SUB_MODE_DRAFTING not in (panel.SUB_MODE_VISION, panel.MODE_AUTONOMOUS, panel.MODE_USER_CONTROLLED)
    assert len(set(_values(panel, 'MODE_') + _values(panel, 'SUB_MODE_'))) == 4


if __name__ == '__main__':
    tests = [value for name, value in sorted(globals().items()) if name.startswith('test_')]
    failures = 0
    for test in tests:
        try:
            test()
            print(f'PASS {test.__name__}')
        except Exception as error:  # noqa: BLE001 - test harness wants to keep going
            failures += 1
            print(f'FAIL {test.__name__}: {error!r}')
    print(f'\n{len(tests) - failures}/{len(tests)} passed')
    sys.exit(1 if failures else 0)
