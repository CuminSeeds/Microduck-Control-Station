# Microduck Control Station (MCS)

MCS is a local FastAPI gateway plus a React/Three.js robot control station. It connects to the
simulator with the same JSON-RPC stream used by the real robot. The default UI is monitor-only until
the operator clicks **解锁操控**. A 150 ms gateway dead-man timer sends a zero velocity command when
the keyboard heartbeat stops.

## Start the local stack

Run the Windows launcher from the repository root. See [setup instructions](../README.md).

Open `http://127.0.0.1:8765`. Microduck Control Station supports the 3D view, WASD/QE movement, keyboard stop,
simulation reset/pause/push, skill calls, live joint telemetry, and target Ghost rendering.

The **录制** button stores 50 Hz state frames as JSONL under `microduck_studio/recordings`.
Choose **离线回放** and select a saved file to replay the same 3D motion without a simulator
or a robot connection. The diagnostics panel also shows battery and motor placeholders,
control-loop rate, and simulator real-time factor.

## Voice control

The Drive page has a **语音指令** button. Press it, speak one short command, then press **结束并识别**.
Recognition runs locally on the Windows computer. Audio is kept in memory, sent only to the local
gateway after recording ends, and discarded after recognition. Install the offline model with
`python tools/setup_voice_model.py` if the launcher did not install it.

The command table includes common alternatives such as **向前** / **往前走**, **后退** / **向后走**,
and **左转** / **向左转**. Polite wrappers such as **请你** and **帮我**, plus short endings such as
**一下** or **吧**, are ignored. The recognized command still has to resolve to one table entry;
negated, compound, or open-ended requests are rejected instead of partially executed. Matching uses
only the small phrase table and string rules, independently of the speech model. **前滚翻**, **啄取**,
**拾取**, **左踢**, and **右踢** map to the simulator's existing skills. The same-sound ASR result
**卓取** or **劫取** is accepted for **啄取**; a lone ambiguous syllable is rejected. The station must be unlocked for
movement and ordinary actions. **停止** remains available while locked. Walking and turning use
700 ms pulses, with speed capped by the selected safety gear.

The gateway also relays `robot.voice.event` notifications as `voice_event` updates to every open
station page. The live 50 Hz `robot.state` feed remains the source of the model's actual pose and
motion, so an onboard voice command is visible along with the resulting robot state. The board-side
recognizer and event publisher need to be added to the robotd fork before microphone commands can
run on a physical Microduck. The upstream robot repository is not modified by this MCS change. The
phrase matcher is small enough to port to the Radxa Zero 3W without an additional ML runtime; this
does not by itself provide onboard speech recognition, which still needs a board-side implementation
and hardware benchmark.

Run the offline regression after starting the local stack.

```powershell
python tools/verify_offline_stack.py
```

For a real robot, configure passwordless OpenSSH access for the Radxa account and select the real
target. The gateway creates a local SSH forward to `/run/robotd.sock` and keeps the same UI protocol.
