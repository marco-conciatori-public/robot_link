"""
Both ends of a status link (layout of every message: panel.py).

Link, the client side: of a status/command server on the RDK X3, the main app's panel endpoint (robot status,
robot commands, STOP included) or the supervisor (system status, recovery actions), or of the Jetson main app's
StatusServer. A Link reconnects forever on its own thread. It keeps the latest status message and when it arrived,
and queues the command results; any other message goes to its on_message callback, if it has one (on the link
thread). Used by the touch panel (every server) and by the Jetson main app (the supervisor's MSG_POWER_OFF). A
reader never uses a status without asking how fresh it is (state()): a link that is down or silent means
"unknown", never stale values.

StatusServer, a server side with no commands: it pushes a status to every connected client at a fixed interval,
which is also the heartbeat their Link checks. Used by the Jetson main app for the panel. (The RDK X3 servers take
commands too and have their own implementation.)
"""

import time
import queue
import socket
import threading

from . import panel
from . import protocol
from . import thread_health
from .common import print_exception

STATE_OK = 'ok'        # connected, status arriving
STATE_STALE = 'stale'  # connected, but no status for longer than the heartbeat timeout (server hung)
STATE_DOWN = 'down'    # not connected

# dead-peer detection, as on the server side
_KEEPALIVE_OPTIONS = (('TCP_KEEPIDLE', 5), ('TCP_KEEPINTVL', 2), ('TCP_KEEPCNT', 3), ('TCP_USER_TIMEOUT', 10000))


def _configure_socket(connection) -> None:
    connection.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
    for option, value in _KEEPALIVE_OPTIONS:
        if hasattr(socket, option):
            try:
                connection.setsockopt(socket.IPPROTO_TCP, getattr(socket, option), value)
            except OSError:
                pass
    connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)


class Link:
    def __init__(self, name: str, host: str, port: int, status_message: str, heartbeat_timeout: float,
                 retry_interval: float = 1.0, connect_timeout: float = 2.0, verbose: int = 0,
                 on_message: dict = None):
        self.name = name
        self.host = host
        self.port = port
        self.status_message = status_message
        self.heartbeat_timeout = heartbeat_timeout
        self.retry_interval = retry_interval
        self.connect_timeout = connect_timeout
        self.verbose = verbose
        self.on_message = dict(on_message or {})  # message name -> callable(args), run on the link thread

        self._socket = None
        self._send_lock = threading.Lock()
        self._status = None
        self._status_time = None  # time.monotonic() of the last status
        self._results = queue.Queue()
        self._next_id = 1
        self._thread = None

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name=f'link_{self.name}', daemon=True)
        self._thread.start()

    # ------------------------------------------------------------------ reading (caller's thread)

    def state(self) -> str:
        if self._socket is None:
            return STATE_DOWN
        if self._status_time is None or time.monotonic() - self._status_time > self.heartbeat_timeout:
            return STATE_STALE
        return STATE_OK

    def status(self):
        """The latest status, or None unless the link is ok (connected and fresh)."""
        return self._status if self.state() == STATE_OK else None

    def pop_results(self) -> list:
        results = []
        while True:
            try:
                results.append(self._results.get_nowait())
            except queue.Empty:
                return results

    def send(self, name: str, args: dict = None):
        """Send a command. Returns its id, or None if the link is down (nothing was sent)."""
        connection = self._socket
        if connection is None:
            return None
        with self._send_lock:
            command_id = self._next_id
            self._next_id += 1
            command_args = dict(args or {})
            command_args['id'] = command_id
            try:
                protocol.send_command(connection, name, command_args)
            except OSError as e:
                if self.verbose >= 1:
                    print(f'Link {self.name}: send failed ({e})')
                self._close(connection)
                return None
        return command_id

    # ------------------------------------------------------------------ connection thread

    def _close(self, connection) -> None:
        if self._socket is connection:
            self._socket = None
        try:
            connection.close()
        except OSError:
            pass

    def _run(self) -> None:
        # in the program's thread health: it beats at every attempt and every message, but waits for both for as
        # long as the server is down or quiet, so only a dead thread counts (no silence thresholds needed)
        thread_health.register()
        while True:
            thread_health.beat()
            connection = None
            try:
                connection = socket.create_connection((self.host, self.port), timeout=self.connect_timeout)
                connection.settimeout(None)
                _configure_socket(connection)
                self._status_time = None
                self._socket = connection
                if self.verbose >= 1:
                    print(f'Link {self.name}: connected to {self.host}:{self.port}')
                while True:
                    message = protocol.recv_command(connection)
                    if message is None:
                        break
                    thread_health.beat()
                    if message['name'] == self.status_message:
                        self._status = message['args']
                        self._status_time = time.monotonic()
                    elif message['name'] == panel.MSG_COMMAND_RESULT:
                        self._results.put(message['args'])
                    elif message['name'] in self.on_message:
                        self.on_message[message['name']](message['args'])
            except (OSError, ValueError) as e:
                # ValueError: a malformed JSON message; drop the connection and start clean
                if self.verbose >= 2:
                    print(f'Link {self.name}: {type(e).__name__}: {e}')
            if connection is not None:
                was_connected = self._socket is connection
                self._close(connection)
                if was_connected and self.verbose >= 1:
                    print(f'Link {self.name}: disconnected')
            time.sleep(self.retry_interval)


class StatusServer:
    """Pushes build_status() as message_name to every connected client every interval seconds. Takes no commands:
    what clients send is never read. Its accept thread (named name) is in the program's thread health; the
    per-client sender threads are short-lived and not tracked."""

    def __init__(self, name: str, host: str, port: int, message_name: str, build_status, interval: float,
                 retry_interval: float = 5.0, verbose: int = 0):
        self.name = name
        self.host = host
        self.port = port
        self.message_name = message_name
        self.build_status = build_status  # callable(seq: int) -> dict, the message args
        self.interval = interval
        self.retry_interval = retry_interval
        self.verbose = verbose
        self._socket = None

    def start(self) -> None:
        threading.Thread(target=self._accept_loop, name=self.name, daemon=True).start()

    def bound_port(self):
        """The port it listens on (the one picked by the system when port was 0), or None before it does."""
        server_socket = self._socket
        return server_socket.getsockname()[1] if server_socket is not None else None

    def _listen(self) -> None:
        while True:
            try:
                server_socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                server_socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                server_socket.bind((self.host, self.port))
                server_socket.listen()
                self._socket = server_socket
                if self.verbose >= 1:
                    print(f'Status server {self.name} listening on {self.host}:{self.port}')
                return
            except OSError as e:
                server_socket.close()
                thread_health.record_exception(exception=e, message=f'Could not bind {self.host}:{self.port}')
                if self.verbose >= 1:
                    print(f'Status server {self.name} could not bind {self.host}:{self.port} ({e}). '
                          f'Retrying in {self.retry_interval}s...')
                time.sleep(self.retry_interval)

    def _accept_loop(self) -> None:
        thread_health.register()
        try:
            self._listen()
            while True:
                connection, address = self._socket.accept()
                thread_health.beat()
                _configure_socket(connection)
                if self.verbose >= 1:
                    print(f'Status server {self.name}: client connected from {address}')
                threading.Thread(target=self._send_loop, args=(connection,), name=f'{self.name}_sender',
                                 daemon=True).start()
        except Exception as e:
            thread_health.report_exception(exception=e, message=f'Status server {self.name} error')

    def _send_loop(self, connection) -> None:
        seq = 0
        failure_reported = False
        try:
            while True:
                seq += 1
                try:
                    status = self.build_status(seq)
                except Exception as e:
                    # a broken status must not end the heartbeat: the client would read it as "program down".
                    # Printed once per client, not at every interval.
                    if not failure_reported:
                        print_exception(exception=e, message=f'Status server {self.name}: status not built')
                        failure_reported = True
                    status = {'seq': seq, 'time': time.time()}
                protocol.send_command(connection, self.message_name, status)
                time.sleep(self.interval)
        except OSError as e:
            # the client went away
            if self.verbose >= 2:
                print(f'Status server {self.name}: client gone ({type(e).__name__}: {e})')
        finally:
            try:
                connection.close()
            except OSError:
                pass
