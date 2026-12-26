from __future__ import annotations

import json
import socket
import socketserver
import threading
import time
from typing import Any

from .constants import API_VERSION, DECIMATION, TIMESTEP
from .controller import PolicyController


class JsonRpcError(Exception):
    pass


class RobotRpcHandler(socketserver.StreamRequestHandler):
    def setup(self) -> None:
        super().setup()
        self.connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self.send_lock = threading.Lock()
        self.subscribed = False
        self.hz = 50
        self.telemetry_thread: threading.Thread | None = None
        self.closed = threading.Event()

    @property
    def controller(self) -> PolicyController:
        return self.server.controller  # type: ignore[attr-defined]

    def send(self, payload: dict[str, Any]) -> None:
        raw = (json.dumps(payload, separators=(",", ":")) + "\n").encode("utf-8")
        with self.send_lock:
            try:
                self.wfile.write(raw)
                self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, OSError):
                self.closed.set()

    def start_telemetry(self) -> None:
        if self.telemetry_thread is not None:
            return
        self.subscribed = True
        self.telemetry_thread = threading.Thread(target=self._telemetry_loop, daemon=True)
        self.telemetry_thread.start()

    def _telemetry_loop(self) -> None:
        while not self.closed.is_set() and self.subscribed:
            with self.controller.world.lock:
                state = self.controller.state()
            self.send({"jsonrpc": "2.0", "method": "robot.state", "params": state})
            self.closed.wait(1.0 / self.hz)

    def handle(self) -> None:
        try:
            for raw in self.rfile:
                if self.closed.is_set():
                    break
                request = None
                try:
                    request = json.loads(raw.decode("utf-8"))
                    if not isinstance(request, dict) or not isinstance(request.get("method"), str):
                        self.send({"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid request"}})
                        continue
                    response = self.dispatch(request)
                    if response is not None:
                        self.send(response)
                except Exception as exc:
                    if isinstance(request, dict) and "id" not in request:
                        continue
                    request_id = request.get("id") if isinstance(request, dict) else None
                    code = -32700 if request is None else -32000
                    self.send({"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": str(exc)}})
        except (ConnectionResetError, BrokenPipeError, OSError):
            pass
        finally:
            self.closed.set()

    def dispatch(self, request: dict[str, Any]) -> dict[str, Any] | None:
        # A request must not change the active skill midway through inference.
        with self.controller.world.lock:
            return self._dispatch_locked(request)

    def _dispatch_locked(self, request: dict[str, Any]) -> dict[str, Any] | None:
        method = request.get("method", "")
        params = request.get("params") or {}
        request_id = request.get("id")
        result: Any
        if method == "hello":
            result = {"api_version": API_VERSION, "server": "microduck-sim", "capabilities": ["sim"]}
        elif method == "robot.model":
            result = self.controller.model()
        elif method == "robot.health":
            result = self.controller.health()
        elif method == "robot.subscribe":
            self.hz = max(1, min(50, int(params.get("hz", 50))))
            self.start_telemetry()
            result = {"accepted": True, "hz": self.hz, "skills": list(self.controller.skill_ticks)}
        elif method == "robot.move":
            self.controller.set_move(float(params.get("vx", 0)), float(params.get("vy", 0)), float(params.get("vyaw", 0)))
            result = {"accepted": True, "move": self.controller.command.tolist()}
        elif method == "robot.state":
            result = self.controller.state()
        elif method == "robot.head":
            self.controller.set_head(*[float(params.get(k, 0)) for k in ("neck_pitch", "head_pitch", "head_yaw", "head_roll")])
            result = {"accepted": True}
        elif method == "robot.pose":
            self.controller.set_body_pose(float(params.get("z", 0)), float(params.get("roll", 0)), float(params.get("pitch", 0)), bool(params.get("active", True)))
            result = {"accepted": True}
        elif method == "robot.mouth":
            self.controller.set_mouth(float(params.get("open", 0)))
            result = {"accepted": True}
        elif method == "robot.init":
            self.controller.world.reset("STAND")
            self.controller.reset()
            result = {"accepted": True}
        elif method == "robot.enable":
            if params.get("toggle") is True:
                self.controller.enabled = not self.controller.enabled
            elif isinstance(params.get("on"), bool):
                self.controller.enabled = params["on"]
            else:
                raise JsonRpcError("enable requires on or toggle")
            if not self.controller.enabled:
                self.controller.stop()
            self.controller.world.set_hold_pose(not self.controller.enabled)
            result = {"accepted": True, "enabled": self.controller.enabled}
        elif method == "robot.stop":
            self.controller.stop()
            result = {"accepted": True}
        elif method == "robot.relax":
            self.controller.enabled = False
            self.controller.world.set_hold_pose(True)
            self.controller.stop()
            result = {"accepted": True}
        elif method == "robot.rest":
            self.controller.world.reset("SIT")
            self.controller.enabled = False
            self.controller.reset(seated=True)
            result = {"accepted": True}
        elif method == "robot.do":
            self.controller.trigger_skill(str(params.get("skill", "")))
            result = {"accepted": True, "skill": params.get("skill")}
        elif method == "robot.sound":
            tag = params.get("tag", "chirp")
            if tag == "chirp":
                self.controller.trigger_chirp()
            result = {"accepted": True, "tag": tag, "playback": "client"}
        elif method == "robot.rebootMotors":
            result = {"accepted": True, "ids": params.get("ids", [])}
        elif method == "sim.info":
            result = self.controller.sim_info()
        elif method == "sim.reset":
            keyframe = str(params.get("keyframe", "STAND")).upper()
            self.controller.world.reset(keyframe)
            self.controller.reset(seated=keyframe == "SIT")
            result = {"accepted": True}
        elif method == "sim.push":
            self.controller.world.push(float(params.get("vx", params.get("magnitude", 0))), float(params.get("vy", 0)))
            result = {"accepted": True}
        elif method == "sim.pause":
            self.controller.world.set_paused(bool(params.get("paused", False)))
            result = {"accepted": True, "paused": self.controller.world.paused}
        elif method == "sim.step":
            was_paused = self.controller.world.paused
            ticks = int(params.get("ticks", 1))
            if not 1 <= ticks <= 500:
                raise JsonRpcError("ticks must be between 1 and 500")
            self.controller.world.paused = False
            try:
                for _ in range(ticks * DECIMATION):
                    self.server.tick_once()  # type: ignore[attr-defined]
            finally:
                self.controller.world.paused = was_paused
            result = {"accepted": True}
        elif method == "sim.config":
            result = {"accepted": True, "use_gt_odom": bool(params.get("use_gt_odom", True))}
        else:
            raise JsonRpcError(f"unknown method {method!r}")
        if "id" not in request:
            return None
        return {"jsonrpc": "2.0", "id": request_id, "result": result}


class RobotRpcServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, address: tuple[str, int], controller: PolicyController):
        super().__init__(address, RobotRpcHandler)
        self.controller = controller
        self._stop = threading.Event()

    def tick_once(self) -> None:
        world = self.controller.world
        with world.lock:
            if world.paused:
                return
            world.step(1)
            if world.tick_count % DECIMATION == 0:
                self.controller.control_tick()

    def run_physics(self) -> None:
        next_tick = time.perf_counter()
        sampled_at = next_tick
        world = self.controller.world
        sim_start = world.data.time
        while not self._stop.is_set():
            self.tick_once()
            next_tick += TIMESTEP
            now = time.perf_counter()
            if now - sampled_at >= .5:
                world.rtf = max(0.0, (world.data.time - sim_start) / (now - sampled_at))
                sampled_at, sim_start = now, world.data.time
            delay = next_tick - now
            if delay > 0:
                time.sleep(delay)
            elif delay < -0.25:
                next_tick = time.perf_counter()

    def close(self) -> None:
        self._stop.set()
        self.shutdown()
        self.server_close()
