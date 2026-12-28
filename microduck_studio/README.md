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

The offline decoder adds 80 ms of silence before the utterance and 1 s after it to flush
the streaming model's last chunk. This adds no recording time. A complete command can include
polite requests and short endings, as in **小鸭，给我来个前滚翻吧**. Try **翻个跟头**,
**捡起来**, **左脚踢一下** or **右脚踢一下** if short words are hard to recognize. Existing
explicit aliases such as **卓取** and **劫取** still resolve directly to **啄取**.

When a phrase fails to match, the gateway compares Mandarin syllables for these four skills.
It requires at least two syllables, a matching character in the same position and one unique
skill. A primary skill name may lack its final syllable. **钱滚** thus prompts a review of
**前滚翻**. The operator has 10 seconds to confirm the suggestion once. A stop, a new voice
request or a manual action invalidates it. The gateway checks current robot state again on
confirmation. A single ambiguous syllable, a negated action or a compound request cannot
start a skill. **停止** remains available while locked. Walking and turning use short pulses
limited by the selected gear.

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
