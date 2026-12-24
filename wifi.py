"""
Wi-Fi of one board, through NetworkManager's command line (nmcli): the networks in range, the one the board is on,
and joining a new one. Shared by the two boards: the RDK X3's supervisor runs it for the touch panel's Wi-Fi page,
the panel itself (on the Jetson) for the Jetson.

Joining a network adds a connection profile for it and brings it up. The profile autoconnects, so the board goes
back to that network by itself from then on (NetworkManager picks among the known networks in range). A profile
that does not come up (a wrong password, the network out of reach) is deleted and the board goes back to the
network it was on, so a failed attempt leaves nothing behind; once the new one is up, the board's other profiles
for the same network name (an old password) are deleted. A network the board has a profile for already can also be
joined with it (connect(saved=True)): nothing typed, and a failure leaves that profile as it was. The scan says
which networks those are (saved). A board whose Wi-Fi is a hotspot (access point mode, the
RDK X3's robot_hotspot) is not switched: the hotspot has its own button.

Everything here blocks (a scan takes seconds, joining up to CONNECT_WAIT): run it off any UI or status thread.
The password goes to nmcli on its command line, so it shows in the process list while nmcli runs: on the robot
only its own programs run, and NetworkManager keeps it anyway, readable by root.
nmcli runs with an English UTF-8 locale, so its errors can be recognised and network names read as they are. Its
terse output (-t) is parsed: fields separated by ':', a ':' or a '\\' inside a value escaped with a '\\'. Only
the standard library: it runs on the RDK X3's Python 3.8 and the Jetson's 3.12.
"""

import os
import re
import time
import subprocess

DEFAULT_INTERFACE = 'wlan0'
SCAN_SETTLE = 4.0  # seconds between asking for a scan and reading its results
CONNECT_WAIT = 45  # seconds NetworkManager is given to bring a network up
NMCLI_TIMEOUT = 15  # seconds for any other nmcli call

SSID_MAX_BYTES = 32  # 802.11
PASSWORD_MIN, PASSWORD_MAX = 8, 63  # a WPA passphrase: printable ASCII; or 64 hex digits, the key itself

# status() 'state'
STATE_CONNECTED = 'connected'
STATE_CONNECTING = 'connecting'
STATE_DISCONNECTED = 'disconnected'
STATE_UNAVAILABLE = 'unavailable'  # the radio off, or no driver
STATE_UNMANAGED = 'unmanaged'  # NetworkManager leaves the interface alone

# status() 'mode', as NetworkManager names it
MODE_CLIENT = 'infrastructure'
MODE_HOTSPOT = 'ap'

WIFI_TYPE = '802-11-wireless'
_ENVIRONMENT = dict(os.environ, LC_ALL='C.UTF-8', LANG='C.UTF-8', LANGUAGE='C')
_UUID = re.compile(r'\(([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})\)')
_HEX_KEY = re.compile(r'^[0-9a-fA-F]{64}$')

# nmcli's errors (stderr) -> what the panel says
_REASONS = (
    ('secrets were required', 'wrong password'),
    ('no network with ssid', 'network not found'),
    ('could not be found', 'network not found'),
    ('timeout', 'the network did not answer in time'),
    ('timed out', 'the network did not answer in time'),
    ('not authorized', 'not allowed to change the network settings'),
    ('insufficient privileges', 'not allowed to change the network settings'),
)


class WifiError(Exception):
    """A Wi-Fi action that did not work, with a reason short enough for the panel. Never holds a password."""


# ---------------------------------------------------------------------- checks (also used by the panel)

def ssid_problem(ssid) -> str:
    """Why ssid cannot be a network name, or None."""
    if not isinstance(ssid, str) or not ssid:
        return 'no network name'
    if len(ssid.encode('utf-8')) > SSID_MAX_BYTES:
        return f'a network name is at most {SSID_MAX_BYTES} bytes'
    return None


def password_problem(password, open_allowed: bool = False) -> str:
    """Why password cannot be a Wi-Fi password, or None. '' is an open network, if open_allowed."""
    if not isinstance(password, str):
        return 'no password'
    if not password:
        return None if open_allowed else f'{PASSWORD_MIN} to {PASSWORD_MAX} characters'
    if _HEX_KEY.match(password):
        return None
    if not all(32 <= ord(character) <= 126 for character in password):
        return 'only letters, digits, symbols and spaces'
    if not PASSWORD_MIN <= len(password) <= PASSWORD_MAX:
        return f'{PASSWORD_MIN} to {PASSWORD_MAX} characters'
    return None


def key_management(password: str, security) -> str:
    """NetworkManager's key-mgmt for a network of that security (nmcli's SECURITY column: 'WPA2', 'WPA1 WPA2',
    'WPA3', 'WPA2 802.1X', 'WEP', '' for open; None when not known, a hidden network) joined with password. None
    for an open network. Raises WifiError for what is not supported."""
    words = str(security or '').upper().split()
    if '802.1X' in words:
        raise WifiError('enterprise networks (802.1X) are not supported')
    if 'WEP' in words and not any(word.startswith('WPA') for word in words):
        raise WifiError('WEP networks are not supported')
    if not password:
        if any(word.startswith('WPA') for word in words):
            raise WifiError('this network needs a password')
        return None
    if 'WPA3' in words and 'WPA2' not in words and 'WPA1' not in words:
        return 'sae'
    return 'wpa-psk'


# ---------------------------------------------------------------------- nmcli

def _nmcli(*arguments, timeout: float = NMCLI_TIMEOUT, check: bool = True) -> subprocess.CompletedProcess:
    try:
        completed = subprocess.run(['nmcli'] + [str(argument) for argument in arguments], stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE, universal_newlines=True, timeout=timeout,
                                   env=_ENVIRONMENT)
    except OSError:
        raise WifiError('nmcli not found: no NetworkManager here')
    except subprocess.TimeoutExpired:
        raise WifiError(f'nmcli took longer than {timeout:.0f} s')
    if check and completed.returncode != 0:
        raise WifiError(reason(completed.stderr or completed.stdout))
    return completed


def reason(message: str) -> str:
    """What nmcli's error message means, short: 'Error: Connection activation failed: Secrets were required, but
    not provided.' -> 'wrong password'. An unknown one is its last line, without 'Error: '."""
    lowered = str(message).lower()
    for marker, text in _REASONS:
        if marker in lowered:
            return text
    lines = [line.strip() for line in str(message).splitlines() if line.strip()]
    text = lines[-1] if lines else 'nmcli failed'
    if text.lower().startswith('error:'):
        text = text[len('error:'):].strip()
    return text[:150]


def split_terse(line: str) -> list:
    """One line of nmcli's terse output into its fields: 'yes:My\\:Net:72' -> ['yes', 'My:Net', '72']."""
    fields, current, escaped = [], [], False
    for character in line:
        if escaped:
            current.append(character)
            escaped = False
        elif character == '\\':
            escaped = True
        elif character == ':':
            fields.append(''.join(current))
            current = []
        else:
            current.append(character)
    if escaped:
        current.append('\\')
    fields.append(''.join(current))
    return fields


def unescape(value: str) -> str:
    """A terse value with its '\\' escapes removed: 'My\\:Net' -> 'My:Net'."""
    characters, escaped = [], False
    for character in value:
        if escaped or character != '\\':
            characters.append(character)
            escaped = False
        else:
            escaped = True
    return ''.join(characters)


def parse_fields(output: str) -> dict:
    """nmcli's terse 'FIELD:value' lines (device show, connection show <id>) into a dict. The value is the rest of
    the line after the field name, unescaped (an unescaped ':' in it stays)."""
    fields = {}
    for line in output.splitlines():
        name, separator, value = line.partition(':')
        if separator:
            fields[name] = unescape(value)
    return fields


def parse_scan(output: str) -> list:
    """`nmcli -t -f ACTIVE,SSID,SIGNAL,SECURITY device wifi list` into one dict per network name: ssid, signal (0 to
    100, the strongest of its access points), security ('' for open), in_use (the board is on it). Hidden networks
    (no name) left out. The one in use first, then the strongest."""
    networks = {}
    for line in output.splitlines():
        if not line.strip():
            continue
        fields = split_terse(line)
        if len(fields) < 4:
            continue
        active, ssid, signal, security = fields[0], fields[1], fields[2], ':'.join(fields[3:])
        if not ssid:
            continue
        try:
            signal = int(signal)
        except ValueError:
            signal = 0
        security = '' if security.strip() in ('', '--') else security.strip()
        in_use = active.strip() in ('yes', '*')
        known = networks.get(ssid)
        if known is None:
            networks[ssid] = {'ssid': ssid, 'signal': signal, 'security': security, 'in_use': in_use}
            continue
        if signal > known['signal']:
            known['signal'] = signal
            known['security'] = security or known['security']
        known['in_use'] = known['in_use'] or in_use
    return sorted(networks.values(), key=lambda network: (not network['in_use'], -network['signal'],
                                                         network['ssid'].lower()))


def _state_name(code: int) -> str:
    """NetworkManager's device state (NMDeviceState) as status() names it."""
    if code == 100:
        return STATE_CONNECTED
    if 40 <= code <= 90:
        return STATE_CONNECTING
    if code == 20:
        return STATE_UNAVAILABLE
    if code == 10:
        return STATE_UNMANAGED
    return STATE_DISCONNECTED


def _active_profile(interface: str):
    """(uuid, ssid, mode) of the profile active on the interface, or None."""
    output = _nmcli('-t', '-f', 'UUID,TYPE,DEVICE', 'connection', 'show', '--active').stdout
    for line in output.splitlines():
        fields = split_terse(line)
        if len(fields) >= 3 and fields[2] == interface:
            ssid, mode = _profile_settings(fields[0])
            return fields[0], ssid, mode
    return None


def _profile_settings(uuid: str) -> tuple:
    """(ssid, mode) of a Wi-Fi profile."""
    fields = parse_fields(_nmcli('-t', '-f', '802-11-wireless.ssid,802-11-wireless.mode', 'connection', 'show',
                                 'uuid', uuid).stdout)
    return fields.get('802-11-wireless.ssid') or None, fields.get('802-11-wireless.mode') or MODE_CLIENT


def in_use_signal(text: str):
    """The signal (0 to 100) of the access point marked in use in the output of `nmcli -t -f AP device show`, None
    when none is. NetworkManager's own figure, the one its scan list shows too. Not /proc/net/wireless: its level is
    in dBm on the Jetson but on a scale of its own on the RDK X3's driver."""
    access_points = {}
    for line in text.splitlines():
        match = re.match(r'AP\[(\d+)\]\.([A-Z-]+):(.*)$', line)
        if match:
            access_points.setdefault(match.group(1), {})[match.group(2)] = match.group(3).strip()
    for access_point in access_points.values():
        if access_point.get('IN-USE') in ('*', 'yes'):
            try:
                return max(0, min(100, int(access_point.get('SIGNAL', ''))))
            except ValueError:
                return None
    return None


def _signal(interface: str):
    """The signal of the network the board is on, 0 to 100, as nmcli shows it (no scan); None when not known."""
    try:
        return in_use_signal(_nmcli('-t', '-f', 'AP', 'device', 'show', interface).stdout)
    except WifiError:
        return None


def _quietly(action) -> None:
    try:
        action()
    except WifiError:
        pass


# ---------------------------------------------------------------------- what the panel asks

def status(interface: str = DEFAULT_INTERFACE) -> dict:
    """The board's Wi-Fi: interface, state (the STATE_ values), ssid (of the network it is on or joining, or of its
    hotspot), mode (MODE_CLIENT, or MODE_HOTSPOT for its own access point), signal (0 to 100, None in a hotspot or
    when not known), ip (IPv4 address, None without). Raises WifiError when nmcli cannot tell."""
    fields = parse_fields(_nmcli('-t', '-f', 'GENERAL.STATE,GENERAL.CONNECTION,IP4.ADDRESS', 'device', 'show',
                                 interface).stdout)
    match = re.match(r'\s*(\d+)', fields.get('GENERAL.STATE', ''))
    state = _state_name(int(match.group(1))) if match else STATE_DISCONNECTED
    ip = None
    for name in sorted(fields):
        if name.startswith('IP4.ADDRESS') and fields[name]:
            ip = fields[name].split('/')[0]
            break
    result = {'interface': interface, 'state': state, 'ssid': None, 'mode': None, 'signal': None, 'ip': ip}
    if state in (STATE_CONNECTED, STATE_CONNECTING):
        active = _active_profile(interface)
        if active is not None:
            result['ssid'], result['mode'] = active[1], active[2]
        if state == STATE_CONNECTED and result['mode'] != MODE_HOTSPOT:
            result['signal'] = _signal(interface)
    return result


def saved_profiles() -> dict:
    """ssid -> uuid of the board's profiles for joining a network (not its own hotspot's): the one used last, when
    a name has several."""
    output = _nmcli('-t', '-f', 'UUID,TYPE,TIMESTAMP', 'connection', 'show').stdout
    newest = {}
    for line in output.splitlines():
        fields = split_terse(line)
        if len(fields) < 2 or fields[1] != WIFI_TYPE:
            continue
        ssid, mode = _profile_settings(fields[0])
        if not ssid or mode == MODE_HOTSPOT:
            continue
        try:
            used = int(fields[2]) if len(fields) > 2 else 0
        except ValueError:
            used = 0
        if ssid not in newest or used > newest[ssid][0]:
            newest[ssid] = (used, fields[0])
    return {ssid: uuid for ssid, (used, uuid) in newest.items()}


def scan(interface: str = DEFAULT_INTERFACE, settle: float = SCAN_SETTLE) -> list:
    """The networks in range (parse_scan), from a fresh scan, each with saved too: the board has a profile for it
    (saved_profiles). Not with the hotspot on: an access point does not scan."""
    active = _active_profile(interface)
    if active is not None and active[2] == MODE_HOTSPOT:
        raise WifiError('the hotspot is on: turn it off first')
    # refused when a scan has just run, or while connecting: the list is then the last one, still recent
    if _nmcli('device', 'wifi', 'rescan', 'ifname', interface, check=False).returncode == 0:
        time.sleep(settle)
    output = _nmcli('-t', '-f', 'ACTIVE,SSID,SIGNAL,SECURITY', 'device', 'wifi', 'list', 'ifname', interface).stdout
    networks = parse_scan(output)
    try:
        saved = saved_profiles()
    except WifiError:
        saved = {}
    for network in networks:
        network['saved'] = network['ssid'] in saved
    return networks


def connect(ssid: str, password: str = '', interface: str = DEFAULT_INTERFACE, security=None, hidden: bool = False,
            wait: float = CONNECT_WAIT, saved: bool = False) -> dict:
    """Join the network ssid with password ('' for an open network), its security as the scan gave it (None for a
    hidden network: WPA with a password, open without). saved: with the board's own profile for it instead
    (connect_saved), password, security and hidden unused. Returns status() once on it. Raises WifiError, the board
    back on the network it was on, when it cannot."""
    if saved:
        return connect_saved(ssid, interface, wait)
    problem = ssid_problem(ssid) or password_problem(password, open_allowed=True)
    if problem:
        raise WifiError(problem)
    management = key_management(password, security)
    before = _active_profile(interface)
    if before is not None and before[2] == MODE_HOTSPOT:
        raise WifiError('the hotspot is on: turn it off first')
    settings = ['802-11-wireless.ssid', ssid]
    if hidden:
        settings += ['802-11-wireless.hidden', 'yes']
    if management is not None:
        settings += ['802-11-wireless-security.key-mgmt', management, '802-11-wireless-security.psk', password]
    added = _nmcli('connection', 'add', 'type', 'wifi', 'ifname', interface, 'con-name', ssid, *settings)
    found = _UUID.search(added.stdout)
    if found is None:
        raise WifiError('the new network profile was not added')
    uuid = found.group(1)
    try:
        _nmcli('--wait', round(wait), 'connection', 'up', 'uuid', uuid, timeout=wait + NMCLI_TIMEOUT)
    except WifiError:
        _quietly(lambda: _nmcli('connection', 'delete', 'uuid', uuid))
        if before is not None:
            _quietly(lambda: _nmcli('--wait', round(wait), 'connection', 'up', 'uuid', before[0],
                                    timeout=wait + NMCLI_TIMEOUT))
        raise
    # the board's older profiles for the same name: a stale password NetworkManager might pick next time
    output = _nmcli('-t', '-f', 'UUID,TYPE', 'connection', 'show').stdout
    for line in output.splitlines():
        fields = split_terse(line)
        if len(fields) < 2 or fields[1] != WIFI_TYPE or fields[0] == uuid:
            continue
        _quietly(lambda: _delete_if_same_network(fields[0], ssid))
    return status(interface)


def connect_saved(ssid: str, interface: str = DEFAULT_INTERFACE, wait: float = CONNECT_WAIT) -> dict:
    """Join the network ssid with the profile the board has for it (saved_profiles). Returns status() once on it.
    Raises WifiError, the board back on the network it was on and the profile kept, when it cannot."""
    problem = ssid_problem(ssid)
    if problem:
        raise WifiError(problem)
    before = _active_profile(interface)
    if before is not None and before[2] == MODE_HOTSPOT:
        raise WifiError('the hotspot is on: turn it off first')
    uuid = saved_profiles().get(ssid)
    if uuid is None:
        raise WifiError('no saved password for this network')
    if before is not None and before[0] == uuid:
        return status(interface)
    try:
        _nmcli('--wait', round(wait), 'connection', 'up', 'uuid', uuid, timeout=wait + NMCLI_TIMEOUT)
    except WifiError:
        if before is not None:
            _quietly(lambda: _nmcli('--wait', round(wait), 'connection', 'up', 'uuid', before[0],
                                    timeout=wait + NMCLI_TIMEOUT))
        raise
    return status(interface)


def _delete_if_same_network(uuid: str, ssid: str) -> None:
    other_ssid, mode = _profile_settings(uuid)
    if other_ssid == ssid and mode != MODE_HOTSPOT:
        _nmcli('connection', 'delete', 'uuid', uuid)
