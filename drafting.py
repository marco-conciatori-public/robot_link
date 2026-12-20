"""
Messages of the card drafting on the command channel (endpoints.COMMAND_PORT), RDK X3 <-> Jetson.

The robot drafts a Magic: The Gathering cube in a sub-mode of the autonomous mode. The RDK X3 owns the mode,
the Jetson the arm camera and the card recognition (the mtg_cube_draft library, a submodule of the Jetson
repo). Framing is protocol.send_command / recv_command: {"name": <str>, "args": <dict>}, and a receiver calls
the handler of a name with the args as keyword arguments. This module is the one place that names them.

RDK X3 -> Jetson
  CMD_SET_DRAFT_MODE  args: active (bool). The robot entered (True) or left (False) the drafting sub-mode. A
                      state, not an event: the RDK X3 also sends it every time the Jetson connects, so a Jetson
                      that restarted or reconnected while the robot was drafting picks the draft up again, and
                      one that receives the state it is already in does nothing. On True the Jetson takes the
                      arm camera at full resolution, settles its focus and loads the hash database and the draft
                      state, and keeps all of it until False, when the camera goes back to the rest of its app.
  CMD_DRAFT_LOOK      no args. "Look and choose": capture the mat and recognise the pack on it. The RDK X3
                      sends it only in the drafting sub-mode, forwarding panel.CMD_DRAFT_LOOK (and any other
                      trigger it gains, such as a button on the robot's body).
  CMD_DRAFT_NEW       no args. A new draft: the pool empty, the next look the first pick of pack 1. The RDK X3
                      sends it only in the drafting sub-mode, forwarding panel.CMD_DRAFT_NEW. Entering the
                      sub-mode starts a new draft as well.
  CMD_DRAFT_UNDO      no args. The last look the draft went on with taken back (mtg_cube_draft PLAN 3.4): the
                      draft as it was before it; again, the look before. The RDK X3 sends it only in the
                      drafting sub-mode, forwarding panel.CMD_DRAFT_UNDO.
  CMD_DRAFT_PLAYERS   args: change (int, 1 or -1). One player more or fewer at the table, the robot
                      included, kept from 1 to mtg_cube_draft's draft_state.MAX_PLAYERS; the Jetson keeps
                      the number for the drafts after too, until its app restarts. The RDK X3 sends it only
                      in the drafting sub-mode, forwarding panel.CMD_DRAFT_MORE_PLAYERS and
                      CMD_DRAFT_FEWER_PLAYERS.

Jetson -> RDK X3
  Nothing yet. The Jetson shows the drafting on the touch panel itself (panel.MSG_JETSON_APP_STATUS, the
  "draft" key, and the frames of panel.JETSON_FRAME_PORT): the RDK X3 has no use for the result so far. The
  arm poses of the glare sweep and, later, pointing at the pick will come here with the tasks that need them.
"""

# commands, RDK X3 -> Jetson
CMD_SET_DRAFT_MODE = 'set_draft_mode'
CMD_DRAFT_LOOK = 'draft_look'
CMD_DRAFT_NEW = 'draft_new'
CMD_DRAFT_UNDO = 'draft_undo'
CMD_DRAFT_PLAYERS = 'draft_players'

RDK_X3_TO_JETSON = (
    CMD_SET_DRAFT_MODE,
    CMD_DRAFT_LOOK,
    CMD_DRAFT_NEW,
    CMD_DRAFT_UNDO,
    CMD_DRAFT_PLAYERS,
)
