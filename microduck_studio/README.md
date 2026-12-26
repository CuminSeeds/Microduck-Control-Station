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

Run the offline regression after starting the local stack.

```powershell
python tools/verify_offline_stack.py
```

For a real robot, configure passwordless OpenSSH access for the Radxa account and select the real
target. The gateway creates a local SSH forward to `/run/robotd.sock` and keeps the same UI protocol.
