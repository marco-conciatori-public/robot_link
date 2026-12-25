"""
Messages of the touch panel links. The touch panel (on the Jetson) is the client of two servers on the RDK X3:
  - the main app's panel endpoint (PORT): robot state, robot commands;
  - the supervisor (SUPERVISOR_PORT): system state, recovery actions, the RDK X3's Wi-Fi. A separate service, so
    it still answers when the main app is down;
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
                          mode, sub_mode, modes, target, targets, vision_model, vision_models (mode and
                            sub_mode: the MODE_ and SUB_MODE_ values below, and others only shown),
                          speed_coefficient, connected_controllers,
                          ros2_vr, lidar_listener, hotspot     ('active' | 'inactive' | 'processing')
                          battery_voltage      float, volts, the RDK X3 battery smoothed (battery.BatteryGauge:
                                               a one-minute average, readings with the wheels turning left out)
                          battery_percent      int 0-100, its charge from that voltage, in steps (5% by default)
                          headlight_on (bool | None, None when no headlight), internal_light_effect (int),
                          voice_session_active, voice_session_source, jetson_command_link (bool),
                          seconds_since_command  float, seconds since the robot last received a command from
                                                 anyone: a controller input (PS2 pad, VR / mobile app, body
                                                 buttons), a panel command or a Jetson function call (voice).
                                                 None before the first one
                          moving               bool, the wheels were last told a non-zero speed
                          obstacle_stop        bool, the lidar is holding the wheels back (user-controlled mode)
                          vision               dict, the last detection of the vision sub-mode, None
                                               outside it or before its first detection:
                            state        'tracking' | 'target_reached' | 'target_lost' | 'searching' (continuous
                                         tracking) or 'found' | 'not_found' (stop and go)
                            num_targets  int; confidence float [0, 1]
                            target_x, target_y  float [-1, 1], where the target is in the RDK X3 camera
                                         image: x > 0 left of the centre, y > 0 below it (0 without a target)
                            age          float, seconds since that detection
                          target_reached_count int, +1 each time the vision mode reaches its target (the jingle)
                          attitude             dict: roll, pitch, yaw (degrees, IMU), None when not read. roll > 0:
                                               the right side down, pitch > 0: the front up (both from the
                                               accelerometer: the motor board gives only the yaw). yaw is the
                                               board's integrated gyro: a heading since power-on, drifting
                                               (~15°/min), not a compass
                          lidar                dict, the lidar's obstacles by sector, None while the lidar
                                               listener is off:
                            sector_angle  float, degrees per sector
                            distances     list, one per sector counter-clockwise from straight ahead (sector 0
                                          covers 0 to sector_angle degrees), metres, None where nothing is
                                          within range
                            range         float, metres: farther obstacles are not reported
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
  CMD_DRAFT_LOOK      "look and choose" in the drafting sub-mode: forwarded to the Jetson (drafting.CMD_DRAFT_LOOK),
                      refused (ok false, with the reason) outside that sub-mode or while the Jetson is not
                      connected. Its result says only that the look was asked for; the look itself shows in the
                      Jetson app status ("draft") and frames. Asked while the drafting guides the parking
                      (DRAFT_PARKING), it ends the parking where the robot stands, and the look follows the focus.
                      A look that cannot see the whole mat brings the parking back, then the focus again.
  CMD_DRAFT_NEW       "new draft" in the drafting sub-mode: the robot's pool emptied, the next look pack 1, pick 1.
                      Forwarded to the Jetson (drafting.CMD_DRAFT_NEW) and refused as CMD_DRAFT_LOOK is; the
                      panel asks for a second tap before sending it, as for its other buttons that lose state.
  CMD_DRAFT_UNDO      "undo" in the drafting sub-mode: the last look the draft went on with taken back, its pick
                      and the pool as they were before it (mtg_cube_draft PLAN 3.4); again, the look before.
                      Forwarded to the Jetson (drafting.CMD_DRAFT_UNDO) and refused as CMD_DRAFT_LOOK is; the
                      panel asks for a second tap, as for CMD_DRAFT_NEW, and offers it once draft.started.
  CMD_DRAFT_MORE_PLAYERS, CMD_DRAFT_FEWER_PLAYERS
                      the players at the table, the robot included, one more or one fewer (from 1 to
                      mtg_cube_draft's draft_state.MAX_PLAYERS): which pack is due back follows from it.
                      Forwarded to the Jetson (drafting.CMD_DRAFT_PLAYERS) and refused as CMD_DRAFT_LOOK is.
                      The panel offers them until the draft's first look (status draft.started).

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
                        wifi              dict, the RDK X3's Wi-Fi (wifi.status(): interface, state, ssid, mode,
                                          signal, ip), read every few seconds and right after a join
  MSG_COMMAND_RESULT  as for the panel endpoint.
  MSG_POWER_OFF       sent to every connected client right before the supervisor powers the RDK X3 off, however
                      it was asked to (SUP_CMD_SHUTDOWN, or the two buttons on the robot's body held together).
                      The clients on the Jetson power it off too. args: reason ('panel' | 'buttons')

Panel -> supervisor
  one of SUPERVISOR_COMMANDS as the message name. args: {"id": ...} plus:
    SUP_CMD_GET_LOG     "lines": int (optional), result data: {"lines": [str, ...]}, oldest first
    SUP_CMD_REBOOT, SUP_CMD_SHUTDOWN   "confirm": true (required, refused otherwise)
    SUP_CMD_WIFI_SCAN   nothing else. Result data: {"networks": [...]}, wifi.scan()'s list (ssid, signal, security,
                        in_use, saved). Takes seconds: the result comes when the scan is done
    SUP_CMD_WIFI_CONNECT  "ssid": str, "password": str ('' for an open network), "security": str or None (the
                        scan's, None for a hidden network), "hidden": bool, "saved": bool (optional: true joins with
                        the board's own profile for that network, the rest unused). Joins that network
                        (wifi.connect(): a failure deletes the new profile, or keeps the saved one, and goes back
                        to the network it was on); result data:
                        {"status": wifi.status()} once on it, or ok false with the reason ("wrong password", ...).
                        Takes up to a minute. Refused with the hotspot on. The password is never logged.
    The Wi-Fi commands run one at a time: another one meanwhile is refused (ok false, "busy").

Jetson main app -> panel (status_link.StatusServer; takes no commands)
  MSG_JETSON_APP_STATUS  sent every JETSON_APP_STATUS_INTERVAL seconds, also a heartbeat
                         (JETSON_APP_HEARTBEAT_TIMEOUT). args:
                           seq, time, uptime   as in MSG_STATUS (uptime: seconds since the Jetson main app started)
                           threads             list of dicts, one per Jetson main-app thread, as in MSG_STATUS
                           threads_summary     dict, number of threads per state
                           voice               dict, the voice interaction:
                             enabled    bool (enable_voice_interaction)
                             state      'idle' | 'listening' (push-to-talk held) | 'thinking' (a request is
                                        being answered: reasoning, then speech synthesis)
                             mic_level  float [0, 1], loudness of the microphone over the last moment
                             speech     list of the clips being played or waiting to be: start (float, Jetson
                                        time.time() of its first sample), interval (float, seconds per level),
                                        levels (list of int 0-100, loudness). On the Jetson clock, which the
                                        panel shares: it follows the speech by itself between two statuses
                             expressions  list of the expressions chosen with the answers, for the eyes: name
                                        (one of VOICE_EXPRESSIONS), start and end (float, Jetson time.time()),
                                        spoken (bool: it goes with a clip of speech, so it starts with its
                                        sound). The one that started last wins; none = the state's own look
                           draft               dict, the card drafting, None outside the drafting sub-mode:
                             state      DRAFT_STARTING (taking the camera, settling its focus, loading the
                                        database), DRAFT_PARKING (the camera live, guiding the robot's parking
                                        until the mat sits in the frame, before the focus is settled; on
                                        entering, and again after a look that could not see the whole mat),
                                        DRAFT_READY (waiting for a look), DRAFT_LOOKING (capturing and
                                        recognising) or DRAFT_ERROR
                             error      str, why it is in DRAFT_ERROR (no camera, ...), None otherwise
                             parking    dict, the parking advice shown, None outside DRAFT_PARKING
                                        (mtg_cube_draft's runtime/parking.py); a new move replaces it only
                                        once it has held for a moment, so a flickering marker cannot flip it:
                               ok          bool, the mat sits in the frame with room to spare
                               move        str, what to do: parked, left, right, closer, back, turn_left,
                                           turn_right, find (no mat in sight) or uncover (a marker covered)
                               instruction str, the same as a sentence, in the robot's own terms
                             players    int, the players the draft goes by (mtg_cube_draft PLAN 3.3); None
                                        when not known, after a pack was not back when due: the first pack
                                        back then says how many
                             started    bool, a look has been placed in this draft (and not taken back)
                             taken_back dict, the look the last CMD_DRAFT_UNDO took back, until the next
                                        look or a new draft; None otherwise. last_look is None meanwhile:
                               pack_number, pick_number  int, where that look fell
                             resumed    dict, the draft kept on disk that entering went on with
                                        (mtg_cube_draft PLAN 3.5), until the next look, an undo or a new
                                        draft; None otherwise. last_look is None meanwhile:
                               pack_number, pick_number  int, where its last look fell
                               drafted     int, the cards it has, the pick from that pack included
                             look_count int, +1 each time a look finishes, so a new result is told from the last
                             last_look  dict, the last look that finished, None before the first:
                               mat_found   bool, the mat's markers were found (nothing else is looked for
                                           without them)
                               mat_whole   bool, the mat's printed field lay whole in the frame; a look
                                           without it brings the parking back (DRAFT_PARKING)
                               cards       list of str, the names of the cards recognised, as said aloud
                               unreadable  int, card-shaped things it could not name, which it asks about
                                           rather than guess
                               seconds     float, capture and recognition
                               pick        str, the name of the card the robot takes, as in cards; None
                                           when there is none: no card read, one it could not read (it
                                           asks rather than pick blind), a doubt, or the mat not whole in
                                           the frame. With taken, the pick made before. With unreadable,
                                           the pick from the cards read: the same pack looked at again
                                           right after a look that could not pick for one it could not read
                                           is the table's answer to go on without it
                               taken       bool, the pick was already taken out of this pack: LOOK tapped
                                           again before the pack went on, so no new pick
                               doubt       str, what does not add up about the look (mtg_cube_draft PLAN
                                           3.3: a count, a card already drafted or in another pack, a pack
                                           back early or late), its cards in question outlined in red; the
                                           look is not placed and nothing is picked until the same look
                                           again confirms it. None when all adds up
                               confirmed   bool, the look had the doubt of the look before (still in
                                           doubt), so it was placed all the same
                               pack_number int, the pack of the draft this look's pack belongs to (a
                                           round of packs starts full, mtg_cube_draft PLAN 3.1); None
                                           when the look placed nothing: no card, a doubt, or the mat
                                           not whole
                               pick_number int, the pick within that pack: 1 at a full pack, one more
                                           for each card fewer; None as pack_number
                               spots       list of dict, one per card on the mat, those read first, for the
                                           panel to write the names on the picture; empty when the mat was
                                           not found. Fractions of the frame (the whole sheet from above):
                                 name        str, as in cards; None for a card it could not read
                                 kind        str, as outlined: read, pick, doubted or unread
                                 x, y        float, the card's centre
                                 width       float, the card's width across

Jetson main app -> panel, arm camera frames for the HUD (JETSON_FRAME_PORT on JETSON_FRAME_HOST)
  No JSON: each message is one JPEG image, protocol.send_message framing, sent as the camera captures it. The
  camera is kept open while a client is connected and closed again some time after the last one leaves.
  In the drafting sub-mode (status "draft" not None) the frames are the drafting view instead, drawn by the
  Jetson: while it guides the parking (DRAFT_PARKING), the camera live, a few frames a second, with the mat's
  field outlined and the frame less the room it needs marked; then a still once the focus is set and at least
  one per finished look: the mat seen from above, warped with the recogniser's homography to the sheet's
  proportions, the cards read outlined in green, the pick outlined thick in PICK_COLOUR, and those it
  could not read or doubts in red (the capture as it is when the mat was not found). Only the picture comes from the
  Jetson: the strip beside it (state, LOOK, the pick's name, the names) the panel draws from the status. The
  drafting keeps the camera for itself, so outside the parking there is no live view to wait for.
  The other way, a client may send FRAME_CMD_FOCUS_SWEEP (protocol.send_command framing, no args) on its connection,
  once, right after connecting: the Wi-Fi page's QR code screen does. The camera then steps its manual focus through
  the values in the Jetson's usb_camera.yaml, one after the other and round again, for as long as that client stays
  connected, and puts the focus back where it was when the last such client leaves. This camera focuses once when it
  opens, then holds, so a phone held up later would stay blurred. The other clients send nothing.
"""

from . import endpoints

PORT = endpoints.PANEL_PORT
SUPERVISOR_PORT = endpoints.SUPERVISOR_PORT
JETSON_APP_HOST = endpoints.JETSON_APP_HOST
JETSON_APP_PORT = endpoints.JETSON_APP_PORT
JETSON_FRAME_HOST = endpoints.JETSON_FRAME_HOST
JETSON_FRAME_PORT = endpoints.JETSON_FRAME_PORT
FRAME_CMD_FOCUS_SWEEP = 'focus_sweep'  # client -> Jetson frame server: step the camera's focus while connected

STATUS_INTERVAL = 0.5    # seconds between two status messages (server default)
HEARTBEAT_TIMEOUT = 3.0  # seconds without a status before the panel shows "main app down"
SUPERVISOR_STATUS_INTERVAL = 2.0
SUPERVISOR_HEARTBEAT_TIMEOUT = 6.0  # seconds without a system status before the panel shows "RDK X3 unreachable"
# twice a second: the panel's face reacts to the voice state (listening, thinking, speaking) from this status
JETSON_APP_STATUS_INTERVAL = 0.5
JETSON_APP_HEARTBEAT_TIMEOUT = 4.0  # seconds without a status before the panel shows "Jetson main app down"
# the expressions the voice's model can give the eyes with an answer: the Jetson's prompt lists them
# (configs/service_interface.yaml) and its panel draws each (MOODS in panel/eyes.py)
VOICE_EXPRESSIONS = ('happy', 'sad', 'surprised', 'angry', 'pensive', 'sleepy')

# message names, server -> panel
MSG_STATUS = 'status'
MSG_COMMAND_RESULT = 'command_result'
MSG_SYSTEM_STATUS = 'system_status'
MSG_POWER_OFF = 'power_off'
MSG_JETSON_APP_STATUS = 'jetson_app_status'

# the robot's "mode" and "sub_mode" in MSG_STATUS that the panel acts on, also used by the RDK X3 main app. The
# autonomous mode has two sub-modes, the vision tracking (it drives the wheels) and the card drafting (motors off)
MODE_USER_CONTROLLED = 'user_controlled'
MODE_AUTONOMOUS = 'autonomous'
SUB_MODE_VISION = 'vision'
SUB_MODE_DRAFTING = 'drafting'

# "draft" state in MSG_JETSON_APP_STATUS
DRAFT_STARTING = 'starting'
DRAFT_PARKING = 'parking'
DRAFT_READY = 'ready'
DRAFT_LOOKING = 'looking'
DRAFT_ERROR = 'error'
# RGB: the pick's thick outline on the drafting picture (the Jetson) and its name in the strip (the panel), one
# colour so the two read as one thing. Cyan: apart from the green of the cards read, the red of those not, and
# the amber of the parking
PICK_COLOUR = (40, 200, 255)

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
CMD_DRAFT_LOOK = 'draft_look'  # only in the drafting sub-mode; the RDK X3 forwards it to the Jetson
CMD_DRAFT_NEW = 'draft_new'  # as CMD_DRAFT_LOOK
CMD_DRAFT_UNDO = 'draft_undo'  # as CMD_DRAFT_LOOK
CMD_DRAFT_MORE_PLAYERS = 'draft_more_players'  # as CMD_DRAFT_LOOK
CMD_DRAFT_FEWER_PLAYERS = 'draft_fewer_players'  # as CMD_DRAFT_LOOK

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
    CMD_DRAFT_LOOK,
    CMD_DRAFT_NEW,
    CMD_DRAFT_UNDO,
    CMD_DRAFT_MORE_PLAYERS,
    CMD_DRAFT_FEWER_PLAYERS,
)

# commands, panel -> supervisor
SUP_CMD_RESTART_MAIN_APP = 'restart_main_app'  # also clears systemd's "crashed too often" stop
SUP_CMD_GET_LOG = 'get_log'                    # last lines of the main app journal
SUP_CMD_REBOOT = 'reboot'                      # needs "confirm": true
SUP_CMD_SHUTDOWN = 'shutdown'                  # needs "confirm": true; the Jetson follows (MSG_POWER_OFF)
SUP_CMD_WIFI_SCAN = 'wifi_scan'                # the networks in range
SUP_CMD_WIFI_CONNECT = 'wifi_connect'          # join a network: ssid, password, security, hidden, saved

SUPERVISOR_COMMANDS = (
    SUP_CMD_RESTART_MAIN_APP,
    SUP_CMD_GET_LOG,
    SUP_CMD_REBOOT,
    SUP_CMD_SHUTDOWN,
    SUP_CMD_WIFI_SCAN,
    SUP_CMD_WIFI_CONNECT,
)
