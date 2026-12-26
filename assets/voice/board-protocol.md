# Onboard voice integration contract

This file describes the robotd-side work needed to connect the onboard microphone to MCS. The MCS
gateway already receives the board event below and forwards it to all open pages. The robotd source
in the separate upstream checkout is intentionally left unchanged here.

## Audio and recognition

- Reuse the existing onboard microphone capture path. Do not open a second ALSA capture stream.
- Feed 16 kHz mono PCM to the same offline `sherpa-onnx` model and the finite phrase map in
  `commands.zh-CN.json`.
- Keep audio in memory only. Do not send audio to the computer or persist it on the board.
- Reject unsupported or ambiguous text. Keep movement as a short bounded pulse. Do not expose
  unrestricted skill names, motor power, restart, or relax commands to speech recognition.
- Resolve `sit` and `stand` from the current robot posture. Use robotd's existing action and safety
  paths so voice does not bypass its control loop or motor limits.

## Event sent to subscribers

After a command is recognized, publish this notification on the same subscriber stream as
`robot.state`:

```json
{
  "jsonrpc": "2.0",
  "method": "robot.voice.event",
  "params": {
    "request_id": "board-generated-unique-id",
    "text": "向前走",
    "intent": "forward",
    "status": "accepted",
    "reason": "",
    "ts_ms": 123456
  }
}
```

Use `status` values `recognized`, `accepted`, `started`, `completed`, `refused`, or `unrecognized`.
Send a final status for every utterance, including refusals. Do not include PCM data or unrelated
state fields. MCS labels this source as **板端语音** and continues to display actual posture from
`robot.state`.

The event publisher should use robotd's existing bounded subscriber fan-out, so a slow UI client
cannot block audio capture or the 50 Hz control loop. A later robotd fork should add a protocol test
for one accepted command and one refused command, plus a board test for microphone capture and
recognition latency.
