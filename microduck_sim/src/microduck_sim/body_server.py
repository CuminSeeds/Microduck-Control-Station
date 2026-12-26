from __future__ import annotations

import json
import socket
import socketserver
from typing import Any

from .constants import JOINT_NAMES, PROTOCOL_VERSION
from .controller import PolicyController


class BodyHandler(socketserver.StreamRequestHandler):
    def setup(self) -> None:
        super().setup()
        self.connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)

    @property
    def controller(self) -> PolicyController:
        return self.server.controller  # type: ignore[attr-defined]

    def handle(self) -> None:
        for raw in self.rfile:
            try:
                request = json.loads(raw.decode())
                answer = self.dispatch(request)
            except Exception as exc:
                answer = {"error": str(exc)}
            self.wfile.write((json.dumps(answer, separators=(",", ":")) + "\n").encode())
            self.wfile.flush()

    def dispatch(self, request: dict[str, Any]) -> dict[str, Any]:
        with self.controller.world.lock:
            return self._dispatch_locked(request)

    def _dispatch_locked(self, request: dict[str, Any]) -> dict[str, Any]:
        op = request.get("op")
        ctl = self.controller
        if op == "hello":
            if request.get("protocol") != PROTOCOL_VERSION:
                raise ValueError(f"unsupported protocol {request.get('protocol')}")
            return {"protocol": PROTOCOL_VERSION, "joints": list(JOINT_NAMES)}
        if op == "read":
            state = ctl.state()
            return {
                "positions": state["joints"],
                "velocities": state["velocities"],
                "currents_ma": state["currents_ma"],
                "trunk_z": state["odom"]["position"][2],
                "trunk": state["odom"]["position"],
                "sim_time": state["t"],
                "imu": {"gyro": state["imu"]["gyro"], "gravity": state["safety"]["gravity"], "quat": state["imu"]["quat"]},
            }
        if op == "write":
            ctl.world.set_targets(request["targets"])
            return {}
        if op == "gain":
            ctl.world.set_gain(float(request["kp"]))
            return {}
        if op == "torque":
            ctl.enabled = bool(request.get("on"))
            ctl.world.set_hold_pose(not ctl.enabled)
            return {}
        if op == "slow":
            return {"volts": 7.4, "temps_c": [32.0] * 15}
        if op == "tof":
            return {"rows": 8, "cols": 8, "distance_mm": [1000] * 64, "status": [0] * 64}
        raise ValueError(f"unknown op {op!r}")


class BodyServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, address: tuple[str, int], controller: PolicyController):
        super().__init__(address, BodyHandler)
        self.controller = controller
