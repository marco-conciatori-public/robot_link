"""
Tests of robot_link.wifi. Run like test_protocol.py.

The parsing of nmcli's output, the password and name checks the panel's keyboard uses, and what joining a network
does around nmcli: a failed attempt must leave no profile behind and put the board back on its network (else a
wrong password would leave the robot off the network until someone logs in), a hotspot must not be switched off
by it, and an old profile for the same network must go. nmcli itself is a fake that keeps a small state of
profiles; what the real one prints was checked on the robot.
"""

import sys
import subprocess
from pathlib import Path

import pytest

# make the robot_link package importable when this file is run directly
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from robot_link import wifi  # noqa: E402


# ---------------------------------------------------------------------- parsing

def test_split_terse_unescapes_colons_and_backslashes():
    assert wifi.split_terse('yes:My\\:Net:72:WPA2') == ['yes', 'My:Net', '72', 'WPA2']
    assert wifi.split_terse('no:back\\\\slash:5:') == ['no', 'back\\slash', '5', '']


def test_parse_fields_keeps_the_rest_of_the_line():
    output = ('GENERAL.STATE:100 (connected)\nGENERAL.CONNECTION:Home\\:5G\nIP4.ADDRESS[1]:192.168.1.10/24\n'
              'IP4.ADDRESS[2]:\n')
    fields = wifi.parse_fields(output)
    assert fields['GENERAL.STATE'] == '100 (connected)'
    assert fields['GENERAL.CONNECTION'] == 'Home:5G'
    assert fields['IP4.ADDRESS[1]'] == '192.168.1.10/24'


def test_parse_scan_merges_access_points_and_sorts():
    output = '\n'.join([
        'no:Neighbour:40:WPA2',
        'no:Home:55:WPA1 WPA2',
        'yes:Home:70:WPA1 WPA2',   # a second access point of the same network, the one in use
        'no::90:WPA2',             # hidden: no name
        'no:Cafe\\: free:30:--',   # open, with a colon in its name
        'no:Strong:80:WPA3',
    ])
    networks = wifi.parse_scan(output)
    assert [network['ssid'] for network in networks] == ['Home', 'Strong', 'Neighbour', 'Cafe: free']
    home = networks[0]
    assert home == {'ssid': 'Home', 'signal': 70, 'security': 'WPA1 WPA2', 'in_use': True}
    assert networks[-1]['security'] == ''


@pytest.mark.parametrize('message, expected', [
    ('Error: Connection activation failed: Secrets were required, but not provided.', 'wrong password'),
    ('Error: Connection activation failed: The Wi-Fi network could not be found.', 'network not found'),
    ('Error: Timeout expired (45 seconds)', 'the network did not answer in time'),
    ('Error: Failed to add \'x\' connection: Insufficient privileges', 'not allowed to change the network settings'),
    ('Error: something else\n', 'something else'),
])
def test_reason(message, expected):
    assert wifi.reason(message) == expected


# ---------------------------------------------------------------------- checks

@pytest.mark.parametrize('password, open_allowed, ok', [
    ('', False, False),
    ('', True, True),
    ('1234567', False, False),
    ('12345678', False, True),
    ('a' * 63, False, True),
    ('z' * 64, False, False),       # 64 characters are a key: hex digits only
    ('0123456789abcdef' * 4, False, True),
    ('pässword', False, False),     # a passphrase is printable ASCII
    ('with space and ~!@#', False, True),
])
def test_password_problem(password, open_allowed, ok):
    assert (wifi.password_problem(password, open_allowed) is None) == ok


def test_ssid_problem_counts_bytes():
    assert wifi.ssid_problem('Home') is None
    assert wifi.ssid_problem('') is not None
    assert wifi.ssid_problem('a' * 32) is None
    assert wifi.ssid_problem('è' * 17) is not None  # 34 bytes


@pytest.mark.parametrize('password, security, expected', [
    ('', '', None),
    ('', None, None),
    ('password', 'WPA2', 'wpa-psk'),
    ('password', 'WPA1 WPA2', 'wpa-psk'),
    ('password', 'WPA2 WPA3', 'wpa-psk'),
    ('password', 'WPA3', 'sae'),
    ('password', None, 'wpa-psk'),
])
def test_key_management(password, security, expected):
    assert wifi.key_management(password, security) == expected


@pytest.mark.parametrize('password, security', [('password', 'WPA2 802.1X'), ('password', 'WEP'), ('', 'WPA2')])
def test_key_management_refuses(password, security):
    with pytest.raises(wifi.WifiError):
        wifi.key_management(password, security)


# ---------------------------------------------------------------------- nmcli around a join

class FakeNmcli:
    """subprocess.run for nmcli, with profiles uuid -> {name, ssid, mode} and the one active on wlan0."""

    def __init__(self):
        self.profiles = {}
        self.active = None
        self.fail_up = {}  # ssid -> nmcli's stderr when its profile is brought up
        self.calls = []
        self.next = 1

    def add_profile(self, ssid, mode=wifi.MODE_CLIENT, name=None, used=0):
        """used: when it was last up (NetworkManager's TIMESTAMP)."""
        uuid = '%08d-0000-0000-0000-000000000000' % self.next
        self.next += 1
        self.profiles[uuid] = {'name': name or ssid, 'ssid': ssid, 'mode': mode, 'used': used}
        return uuid

    def run(self, command, **kwargs):
        assert command[0] == 'nmcli'
        arguments = command[1:]
        self.calls.append(arguments)
        if arguments[:2] == ['--wait', arguments[1]]:
            arguments = arguments[2:]
        output, error, code = self.answer(arguments)
        return subprocess.CompletedProcess(command, code, output, error)

    def answer(self, arguments):
        if arguments[:1] == ['-t']:
            fields, rest = arguments[2], arguments[3:]
            if rest == ['connection', 'show', '--active']:
                return ('%s:%s:wlan0\n' % (self.active, wifi.WIFI_TYPE) if self.active else ''), '', 0
            if rest == ['connection', 'show']:
                if fields.endswith(',TIMESTAMP'):
                    return ''.join('%s:%s:%d\n' % (uuid, wifi.WIFI_TYPE, profile['used'])
                                   for uuid, profile in self.profiles.items()), '', 0
                return ''.join('%s:%s\n' % (uuid, wifi.WIFI_TYPE) for uuid in self.profiles), '', 0
            if rest[:3] == ['connection', 'show', 'uuid']:
                profile = self.profiles[rest[3]]
                return '802-11-wireless.ssid:%s\n802-11-wireless.mode:%s\n' % (
                    profile['ssid'].replace(':', '\\:'), profile['mode']), '', 0
            if rest[:2] == ['device', 'show']:
                if self.active is None:
                    return 'GENERAL.STATE:30 (disconnected)\nGENERAL.CONNECTION:\n', '', 0
                return ('GENERAL.STATE:100 (connected)\nGENERAL.CONNECTION:%s\nIP4.ADDRESS[1]:192.168.1.10/24\n'
                        % self.profiles[self.active]['name']), '', 0
            if rest[:3] == ['device', 'wifi', 'list']:
                return 'yes:Home:70:WPA2\nno:Cafe:30:\n', '', 0
            raise AssertionError(arguments)
        if arguments[:3] == ['device', 'wifi', 'rescan']:
            return '', '', 0
        if arguments[:2] == ['connection', 'add']:
            settings = arguments[arguments.index('con-name') + 2:]
            ssid = settings[settings.index('802-11-wireless.ssid') + 1]
            uuid = self.add_profile(ssid)
            self.profiles[uuid]['settings'] = settings
            return "Connection '%s' (%s) successfully added.\n" % (ssid, uuid), '', 0
        if arguments[:3] == ['connection', 'up', 'uuid']:
            uuid = arguments[3]
            ssid = self.profiles[uuid]['ssid']
            if ssid in self.fail_up:
                return '', self.fail_up[ssid], 4
            self.active = uuid
            return 'Connection successfully activated\n', '', 0
        if arguments[:3] == ['connection', 'delete', 'uuid']:
            self.profiles.pop(arguments[3])
            if self.active == arguments[3]:
                self.active = None
            return '', '', 0
        raise AssertionError(arguments)


@pytest.fixture
def nmcli(monkeypatch):
    fake = FakeNmcli()
    monkeypatch.setattr(wifi.subprocess, 'run', fake.run)
    monkeypatch.setattr(wifi.time, 'sleep', lambda seconds: None)
    monkeypatch.setattr(wifi, '_signal', lambda interface: 64)
    return fake


def test_connect_brings_the_new_network_up_and_drops_its_old_profiles(nmcli):
    nmcli.active = nmcli.add_profile('Office')
    old_home = nmcli.add_profile('Home', name='Home old')
    hotspot = nmcli.add_profile('Home', mode=wifi.MODE_HOTSPOT, name='robot_hotspot')  # same name, never deleted
    status = wifi.connect('Home', 'new password', security='WPA2')
    assert status == {'interface': 'wlan0', 'state': wifi.STATE_CONNECTED, 'ssid': 'Home',
                      'mode': wifi.MODE_CLIENT, 'signal': 64, 'ip': '192.168.1.10'}
    assert old_home not in nmcli.profiles and hotspot in nmcli.profiles
    assert sorted(profile['ssid'] for profile in nmcli.profiles.values()) == ['Home', 'Home', 'Office']
    new = nmcli.profiles[nmcli.active]
    assert new['settings'] == ['802-11-wireless.ssid', 'Home', '802-11-wireless-security.key-mgmt', 'wpa-psk',
                               '802-11-wireless-security.psk', 'new password']


def test_a_failed_connect_leaves_no_profile_and_goes_back(nmcli):
    office = nmcli.active = nmcli.add_profile('Office')
    nmcli.fail_up['Home'] = 'Error: Connection activation failed: Secrets were required, but not provided.\n'
    with pytest.raises(wifi.WifiError, match='wrong password'):
        wifi.connect('Home', 'bad password', security='WPA2')
    assert list(nmcli.profiles) == [office]
    assert nmcli.active == office
    assert nmcli.calls[-1][-1] == office  # brought up again


def test_connect_an_open_hidden_network(nmcli):
    wifi.connect('Secret', '', hidden=True)
    settings = nmcli.profiles[nmcli.active]['settings']
    assert settings == ['802-11-wireless.ssid', 'Secret', '802-11-wireless.hidden', 'yes']


def test_connect_does_not_switch_a_hotspot_off(nmcli):
    nmcli.active = nmcli.add_profile('RDK-X3-Robot', mode=wifi.MODE_HOTSPOT, name='robot_hotspot')
    with pytest.raises(wifi.WifiError, match='hotspot'):
        wifi.connect('Home', 'password', security='WPA2')
    assert len(nmcli.profiles) == 1
    with pytest.raises(wifi.WifiError, match='hotspot'):
        wifi.scan()


def test_saved_profiles_leave_the_hotspot_out_and_keep_the_one_used_last(nmcli):
    old_home = nmcli.add_profile('Home', name='Home old', used=100)
    home = nmcli.add_profile('Home', used=200)
    nmcli.add_profile('RDK-X3-Robot', mode=wifi.MODE_HOTSPOT, name='robot_hotspot', used=300)
    cafe = nmcli.add_profile('Cafe')
    assert wifi.saved_profiles() == {'Home': home, 'Cafe': cafe}
    assert old_home in nmcli.profiles


def test_the_scan_says_which_networks_are_saved(nmcli):
    nmcli.add_profile('Home')
    assert [(network['ssid'], network['saved']) for network in wifi.scan()] == [('Home', True), ('Cafe', False)]


def test_connect_with_the_saved_profile(nmcli):
    office = nmcli.active = nmcli.add_profile('Office')
    home = nmcli.add_profile('Home')
    status = wifi.connect('Home', '', security='WPA2', saved=True)
    assert status['ssid'] == 'Home' and nmcli.active == home
    assert set(nmcli.profiles) == {office, home}  # nothing added, nothing deleted
    assert not any(call[:2] == ['connection', 'add'] for call in nmcli.calls)


def test_a_failed_saved_connect_keeps_the_profile_and_goes_back(nmcli):
    office = nmcli.active = nmcli.add_profile('Office')
    home = nmcli.add_profile('Home')
    nmcli.fail_up['Home'] = 'Error: Connection activation failed: Secrets were required, but not provided.\n'
    with pytest.raises(wifi.WifiError, match='wrong password'):
        wifi.connect('Home', saved=True)
    assert set(nmcli.profiles) == {office, home} and nmcli.active == office


def test_a_saved_connect_needs_a_saved_profile(nmcli):
    office = nmcli.active = nmcli.add_profile('Office')
    with pytest.raises(wifi.WifiError, match='no saved password'):
        wifi.connect('Home', saved=True)
    assert nmcli.active == office
    # already on it: nothing to do
    assert wifi.connect('Office', saved=True)['ssid'] == 'Office'
    assert not any(call[:2] == ['connection', 'up'] for call in nmcli.calls)


def test_connect_checks_before_calling_nmcli(nmcli):
    with pytest.raises(wifi.WifiError):
        wifi.connect('Home', 'short', security='WPA2')
    with pytest.raises(wifi.WifiError):
        wifi.connect('Corp', 'password', security='WPA2 802.1X')
    assert nmcli.calls == []


def test_status_and_scan(nmcli):
    assert wifi.status()['state'] == wifi.STATE_DISCONNECTED
    nmcli.active = nmcli.add_profile('RDK-X3-Robot', mode=wifi.MODE_HOTSPOT, name='robot_hotspot')
    status = wifi.status()
    assert status['mode'] == wifi.MODE_HOTSPOT and status['ssid'] == 'RDK-X3-Robot' and status['signal'] is None
    nmcli.active = nmcli.add_profile('Home')
    assert [network['ssid'] for network in wifi.scan()] == ['Home', 'Cafe']


def test_a_missing_nmcli_is_a_wifi_error(monkeypatch):
    def missing(*args, **kwargs):
        raise FileNotFoundError('nmcli')
    monkeypatch.setattr(wifi.subprocess, 'run', missing)
    with pytest.raises(wifi.WifiError, match='nmcli'):
        wifi.status()


if __name__ == '__main__':
    sys.exit(pytest.main([__file__, '-q']))


def test_in_use_signal():
    # as both boards printed it on 2026-12-24 (NM 1.22 on the RDK X3 lists BSSID too, NM 1.10 on the Jetson not)
    rdk_x3 = ('AP[1].IN-USE:*\nAP[1].BSSID:60\\:1B\\:52\\:40\\:19\\:8C\nAP[1].SSID:Home\nAP[1].SIGNAL:63\n'
              'AP[2].IN-USE: \nAP[2].SSID:Other\\:5G\nAP[2].SIGNAL:80\n')
    jetson = 'AP[1].IN-USE: \nAP[1].SSID:Other\nAP[1].SIGNAL:90\nAP[2].IN-USE:*\nAP[2].SSID:Home\nAP[2].SIGNAL:65\n'
    assert wifi.in_use_signal(rdk_x3) == 63
    assert wifi.in_use_signal(jetson) == 65
    assert wifi.in_use_signal('AP[1].IN-USE: \nAP[1].SIGNAL:63\n') is None
    assert wifi.in_use_signal('') is None
