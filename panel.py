"""
Messages of the touch panel links. The touch panel (on the Jetson) is the client of two servers on the RDK X3:
  - the main app's panel endpoint (PORT): robot state, robot commands;
  - the supervisor (SUPERVISOR_PORT): system state, recovery actions. A separate service, so it still answers
    when the main app is down;
and of one on the Jetson itself, the Jetson main app (JETSON_APP_PORT on JETSON_APP_HOST): its thread health.

Framing is protocol.send_command / recv_command: every message is a JSON object {"name": <str>, "args": <dict>}.
This module is the one place that names the messages and the commands, so the two sides cannot drift apart.

Server -> panel
  MSG_STATUS          sent every STATUS_INTERVAL seconds. It is also the heartbeat: the panel treats the main
                      app as down when no status arrives for HEARTBEAT_TIMEOUT seconds. args (every key always
                      present, a value is None when the main app cannot read it):
                        seq                 int, +1 per status message on this connection
                        time                float, RDK X3 wall clock (time.time())
                        uptime              float, seconds since the main app started
                        robot               dict, robot state:
                          mode, sub_mode, modes, target, targets, vision_model, vision_models,
                          speed_coefficient, battery_voltage, connected_controllers,
                          ros2_vr, lidar_listener, hotspot     ('active' | 'inactive' | 'processing')
                          headlight_on (bool | None, None when no headlight), internal_light_effect (int),
                          voice_session_active, voice_session_source, jetson_command_link (bool)
                        threads             list of dicts, one per main-app thread (thread_health.snapshot()):
                          name, state ('ok' | 'warning' | 'error' | 'stopped'), reason, alive,
                          seconds_since_beat, beat_count, uptime, last_error, seconds_since_error,
                          last_error_time, error_count
                        threads_summary     dict, number of threads per state
  MSG_COMMAND_RESULT  one per command received. args: id (echoed from the command, or None), command,
                      ok (bool), error (str | None), data (command specific, None for most commands)

Panel -> server
  one of COMMANDS as the message name. args: {"id": <anything JSON>} (optional, echoed in the result).
  Commands take no other arguments.

Supervisor -> panel
  MSG_SYSTEM_STATUS   sent every SUPERVISOR_STATUS_INTERVAL seconds, also a heartbeat (SUPERVISOR_HEARTBEAT_TIMEOUT).
                      args (a value is None when it cannot be read):
                        seq, time         as in MSG_STATUS
                        uptime            float, seconds since the RDK X3 booted
                        cpu_percent       float, whole CPU; load_average: [1, 5, 15 min]
                        ram               dict: used_mb, total_mb, percent
                        disk              dict (root filesystem): used_gb, total_gb, percent
                        disk_errors       dict (root filesystem, see common.root_disk_errors): count (ext4
                                          errors until e2fsck repairs them), last_error_time (unix time or None)
                        temperature_c     float, SoC temperature
                        ips               dict, interface name -> IPv4 address (lo excluded)
                        tailscale         dict: state ('Running' | 'NeedsLogin' | 'Stopped' | ...), ips (list)
                        main_app          dict: state (systemd ActiveState: 'active' | 'activating' | 'failed' |
                                          'inactive' ...), sub_state, pid, restarts (since the unit was started),
                                          cpu_percent, ram_mb
                        fan               dict: state (systemd ActiveState of the fan unit)
  MSG_COMMAND_RESULT  as for the panel endpoint.
  MSG_POWER_OFF       sent to every connected client right before the supervisor powers the RDK X3 off, however
                      it was asked to (SUP_CMD_SHUTDOWN, or the two buttons on the robot's body held together).
                      The clients on the Jetson power it off too. args: reason ('panel' | 'buttons')

Panel -> supervisor
  one of SUPERVISOR_COMMANDS as the message name. args: {"id": ...} plus:
    SUP_CMD_GET_LOG     "lines": int (optional), result data: {"lines": [str, ...]}, oldest first
    SUP_CMD_REBOOT, SUP_CMD_SHUTDOWN   "confirm": true (required, refused otherwise)

Jetson main app -> panel (status_link.StatusServer; takes no commands)
  MSG_JETSON_APP_STATUS  sent every JETSON_APP_STATUS_INTERVAL seconds, also a heartbeat
                         (JETSON_APP_HEARTBEAT_TIMEOUT). args:
                           seq, time, uptime   as in MSG_STATUS (uptime: seconds since the Jetson main app started)
                           threads             list of dicts, one per Jetson main-app thread, as in MSG_STATUS
                           threads_summary     dict, number of threads per state
"""

from . import endpoints

PORT = endpoints.PANEL_PORT
SUPERVISOR_PORT = endpoints.SUPERVISOR_PORT
JETSON_APP_HOST = endpoints.JETSON_APP_HOST
JETSON_APP_PORT = endpoints.JETSON_APP_PORT

STATUS_INTERVAL = 0.5    # seconds between two status messages (server default)
HEARTBEAT_TIMEOUT = 3.0  # seconds without a status before the panel shows "main app down"
SUPERVISOR_STATUS_INTERVAL = 2.0
SUPERVISOR_HEARTBEAT_TIMEOUT = 6.0  # seconds without a system status before the panel shows "RDK X3 unreachable"
JETSON_APP_STATUS_INTERVAL = 1.0
JETSON_APP_HEARTBEAT_TIMEOUT = 4.0  # seconds without a status before the panel shows "Jetson main app down"

# message names, server -> panel
MSG_STATUS = 'status'
MSG_COMMAND_RESULT = 'command_result'
MSG_SYSTEM_STATUS = 'system_status'
MSG_POWER_OFF = 'power_off'
MSG_JETSON_APP_STATUS = 'jetson_app_status'

# MSG_POWER_OFF reasons
POWER_OFF_REASON_PANEL = 'panel'
POWER_OFF_REASON_BUTTONS = 'buttons'

# commands, panel -> server
CMD_STOP = 'stop'  # wheels to zero and leave any autonomous mode; never queued behind other commands
CMD_NEXT_MODE = 'next_mode'
CMD_NEXT_SUB_MODE = 'next_sub_mode'
CMD_NEXT_TARGET = 'next_target'
CMD_PREVIOUS_TARGET = 'previous_target'
CMD_NEXT_VISION_MODEL = 'next_vision_model'
CMD_PREVIOUS_VISION_MODEL = 'previous_vision_model'
CMD_SPEED_UP = 'speed_up'
CMD_SPEED_DOWN = 'speed_down'
CMD_TOGGLE_HEADLIGHT = 'toggle_headlight'
CMD_NEXT_LIGHT_EFFECT = 'next_light_effect'
CMD_LIGHTS_OFF = 'lights_off'
CMD_TOGGLE_LIDAR = 'toggle_lidar'
CMD_TOGGLE_HOTSPOT = 'toggle_hotspot'
CMD_TOGGLE_ROS2 = 'toggle_ros2'

COMMANDS = (
    CMD_STOP,
    CMD_NEXT_MODE,
    CMD_NEXT_SUB_MODE,
    CMD_NEXT_TARGET,
    CMD_PREVIOUS_TARGET,
    CMD_NEXT_VISION_MODEL,
    CMD_PREVIOUS_VISION_MODEL,
    CMD_SPEED_UP,
    CMD_SPEED_DOWN,
    CMD_TOGGLE_HEADLIGHT,
    CMD_NEXT_LIGHT_EFFECT,
    CMD_LIGHTS_OFF,
    CMD_TOGGLE_LIDAR,
    CMD_TOGGLE_HOTSPOT,
    CMD_TOGGLE_ROS2,
)

# commands, panel -> supervisor
SUP_CMD_RESTART_MAIN_APP = 'restart_main_app'  # also clears systemd's "crashed too often" stop
SUP_CMD_GET_LOG = 'get_log'                    # last lines of the main app journal
SUP_CMD_REBOOT = 'reboot'                      # needs "confirm": true
SUP_CMD_SHUTDOWN = 'shutdown'                  # needs "confirm": true; the Jetson follows (MSG_POWER_OFF)

SUPERVISOR_COMMANDS = (
    SUP_CMD_RESTART_MAIN_APP,
    SUP_CMD_GET_LOG,
    SUP_CMD_REBOOT,
    SUP_CMD_SHUTDOWN,
)
