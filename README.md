# robot_link

Shared code for the two onboard computers of the Yahboom RDK X3 robot:

- the **RDK X3** board (`yahboom_rdk_x3_robot`), the "brain", and
- the **Jetson Nano** (`voice_robot_interaction`), voice + arm camera.

They talk over a wired point-to-point Ethernet link. This package is the single source of
truth for everything that must match on both sides, so the two can never drift apart.

## Modules

| Module        | Purpose |
|---------------|---------|
| `protocol.py` | Wire framing: `recv_exactly`, `send_message`/`recv_message` (length-prefixed), `send_command`/`recv_command` (JSON), `send_audio_frame`/`recv_audio_frame` (VAD-tagged mic frames). |
| `config.py`   | YAML config loader (`import_args`). Priority: kwargs > CLI > YAML > defaults. |
| `common.py`   | `pretty_print_dict`, `print_exception`. |
| `endpoints.py`| Canonical host, ports, and audio sample rates. |
| `panel.py`    | Touch panel link: message names, command names and the status layout (RDK X3 main app <-> panel). |
| `drafting.py` | Card drafting on the command channel: the messages between the RDK X3, which owns the drafting sub-mode, and the Jetson, which recognises the cards. |
| `status_link.py` | `Link`: reconnecting client of the panel endpoint, the supervisor or a `StatusServer` (latest status + freshness, command results, other messages to callbacks). `StatusServer`: pushes a status to every client at a fixed interval, no commands (the Jetson main app's thread health for the panel). |
| `battery.py`  | Battery charge from its voltage: `lipo_percent` (LiPo discharge curve, per cell) and `BatteryGauge` (smooths a stream of readings, leaves out those under load, shows the percentage in steps with hysteresis). The RDK X3 feeds it the motor board's readings; the Jetson's own battery will use it too. |
| `wifi.py`     | A board's Wi-Fi through NetworkManager (`nmcli`): `status`, `scan`, `connect` (a new profile brought up; a failure deletes it and goes back to the network the board was on), and the name and password checks the panel's keyboard shows. The RDK X3's supervisor and the touch panel (for the Jetson) both run it. |
| `thread_health.py` | Per-process thread health registry (`beat`, `report_exception`, `mark_stopped`, `snapshot`): each main app's threads report here, the touch panel shows them. Each program reads its thresholds with `configure(yaml_path)`. |

No ROS2 dependency, so it imports cleanly on the Jetson (no Foxy). Dependencies: standard
library plus PyYAML.

## How it is consumed

Included in both repositories as a **git submodule**, mounted as `robot_link/` on each
computer's Python path so both `import robot_link.protocol`. Each repo keeps a thin local
`args.py` / `utils.py` shim that re-exports from here, so existing `import args` /
`import utils` call sites keep working while the implementation lives in one place.

## Tests

```bash
python robot_link/tests/test_protocol.py      # run from the package's parent directory
# or
python -m pytest robot_link/tests/
```
