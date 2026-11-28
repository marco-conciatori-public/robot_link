"""
Messages of the touch panel link: the main app on the RDK X3 (server) <-> the touch panel on the Jetson (client).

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
                      ok (bool), error (str | None)

Panel -> server
  one of COMMANDS as the message name. args: {"id": <anything JSON>} (optional, echoed in the result).
  Commands take no other arguments.
"""

from . import endpoints

PORT = endpoints.PANEL_PORT

STATUS_INTERVAL = 0.5    # seconds between two status messages (server default)
HEARTBEAT_TIMEOUT = 3.0  # seconds without a status before the panel shows "main app down"

# message names, server -> panel
MSG_STATUS = 'status'
MSG_COMMAND_RESULT = 'command_result'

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
