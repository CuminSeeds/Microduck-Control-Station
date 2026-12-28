from __future__ import annotations

import asyncio
import json
import logging
import math
import os
import time
import uuid
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from fastapi import Body, FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from .models import ConnectRequest
from .recorder import SessionRecorder
from .ssh_tunnel import SshTunnelManager
from .transport import RobotTransport
from .voice import MAX_SECONDS, SAMPLE_RATE, SKILLS, OfflineRecognizer, VoiceCommands, VoiceUnavailable, microphone_status
from .watchdog import SafetyGate

log = logging.getLogger("microduck-control-station")
SIM_PORT = int(os.environ.get("MCS_SIM_PORT", "9877"))
ROBOT_HOST = os.environ.get("MCS_ROBOT_HOST", "microduck.local")
ROBOT_USER = os.environ.get("MCS_ROBOT_USER", "radxa")
REVIEW_SECONDS = 10


@dataclass(frozen=True)
class VoiceReview:
    request_id: str
    text: str
    skill: str
    epoch: int
    expires: float


class Gateway:
    def __init__(self) -> None:
        self.transport: RobotTransport | None = None
        self.target: dict[str, Any] | None = None
        self.clients: set[WebSocket] = set()
        self.operator: WebSocket | None = None
        self._session_lock = asyncio.Lock()
        self.armed = False
        self.control_epoch = 0
        self.gear = "slow"
        self.latest_state: dict[str, Any] | None = None
        self.latest_health: dict[str, Any] | None = None
        self.sim_info: dict[str, Any] | None = None
        self.replay_task: asyncio.Task[None] | None = None
        self.replay_name: str | None = None
        self.replay_speed = 1.0
        self.ssh = SshTunnelManager()
        self.recorder = SessionRecorder(Path(__file__).resolve().parents[3] / "recordings")
        self.safety = SafetyGate(self._zero_velocity)
        self.voice = OfflineRecognizer()
        self.voice_commands = VoiceCommands()
        self._voice_request_id = ""
        self._voice_review: VoiceReview | None = None
        self.voice_motion_task: asyncio.Task[None] | None = None

    async def broadcast(self, message: dict[str, Any]) -> None:
        dead = []
        for client in tuple(self.clients):
            try:
                if message.get("type") == "session" and message.get("armed") and client is not self.operator:
                    await client.send_json({**message, "armed": False})
                else:
                    await client.send_json(message)
            except Exception:
                dead.append(client)
        for client in dead:
            self.clients.discard(client)

    async def on_state(self, state: dict[str, Any]) -> None:
        if self.transport is None:
            return
        self.latest_state = state
        self.recorder.append("state", state)
        await self.broadcast({"type": "state", "ts_ms": int(state.get("t", 0) * 1000), "data": state})

    async def connect(self, request: ConnectRequest) -> dict[str, Any]:
        async with self._session_lock:
            if self.operator or self.recorder.recording:
                raise ValueError("请先停止操控和录制，再切换连接")
            await self._disconnect()
            return await self._connect(request)

    async def _transport_lost(self, transport: RobotTransport) -> None:
        async with self._session_lock:
            if transport is self.transport:
                await self._disconnect()
                await self.broadcast({"type": "event", "level": "error", "code": "LINK_LOST",
                                      "message": "机器人或模拟器连接已中断，请检查服务后重新连接"})

    async def _connect(self, request: ConnectRequest) -> dict[str, Any]:
        host, port = request.host, request.port or SIM_PORT
        if request.target_type == "sim":
            host, port = request.host or "127.0.0.1", request.port or SIM_PORT
        elif request.target_type == "real_ssh":
            if not request.ssh_user:
                raise ValueError("ssh_user is required for a real SSH target")
            try:
                port = await self.ssh.open(request.ssh_user, request.host, request.port or 9876, request.remote_socket)
            except Exception:
                await self.ssh.close()
                raise
            host = "127.0.0.1"
        self.transport = RobotTransport(host, port, on_state=self.on_state, on_lost=self._transport_lost,
                                        on_voice_event=self.on_voice_event)
        try:
            hello = await self.transport.connect(request.subscribe_hz)
            model = await self.transport.request("robot.model")
            self.target = {**request.model_dump(), "host": host, "port": port, "hello": hello, "model": model}
            self.armed = False
            self.safety.set_armed(False)
            self.safety.start()
            await self.broadcast({"type": "session", "connected": True, "target": self.target, "armed": False, "speed_gear": self.gear, "is_sim": request.target_type == "sim"})
            if request.target_type == "sim":
                try:
                    self.sim_info = await self.transport.request("sim.info")
                    await self.broadcast({"type": "sim_info", "data": self.sim_info})
                except Exception:
                    self.sim_info = None
            return self.target
        except Exception:
            await self._disconnect()
            raise

    async def start_replay(self, name: str, speed: float = 1.0) -> dict[str, Any]:
        async with self._session_lock:
            if self.transport or self.recorder.recording:
                raise ValueError("请先停止录制并断开当前连接")
            frames = await asyncio.to_thread(self.recorder.load_states, name)
            await self._disconnect()
            return await self._start_replay(name, speed, frames)

    async def _start_replay(self, name: str, speed: float, frames: list[tuple[float, dict[str, Any]]]) -> dict[str, Any]:
        self.replay_name = Path(name).name
        self.replay_speed = max(0.1, min(4.0, float(speed)))
        self.target = {
            "target_type": "replay",
            "label": f"离线回放 · {self.replay_name}",
            "recording": self.replay_name,
            "speed": self.replay_speed,
            "frames": len(frames),
        }
        self.armed = False
        await self.broadcast({"type": "session", "connected": True, "target": self.target, "armed": False, "speed_gear": self.gear, "is_sim": False, "is_replay": True})
        self.replay_task = asyncio.create_task(self._replay_loop(frames))
        return self.target

    async def _replay_loop(self, frames: list[tuple[float, dict[str, Any]]]) -> None:
        previous = frames[0][0]
        try:
            for timestamp, state in frames:
                delay = max(0.0, (timestamp - previous) / self.replay_speed)
                if delay:
                    await asyncio.sleep(min(delay, 2.0))
                previous = timestamp
                self.latest_state = state
                await self.broadcast({"type": "state", "ts_ms": int(timestamp * 1000), "data": state})
            await self.broadcast({"type": "event", "level": "info", "code": "REPLAY_DONE", "message": "离线回放已结束"})
        except asyncio.CancelledError:
            return
        finally:
            if self.replay_task is asyncio.current_task():
                self.replay_task = None
                self.replay_name = None
                previous_target, self.target = self.target, None
                await self.broadcast({"type": "session", "connected": False, "target": previous_target, "armed": False, "is_replay": True})

    async def disconnect(self) -> None:
        async with self._session_lock:
            await self._disconnect()

    async def _disconnect(self) -> None:
        self.control_epoch += 1
        self._voice_review = None
        await self._cancel_voice_motion()
        was_armed = self.armed or self.operator is not None
        # Drop the public session atomically before closing sockets. A late
        # state frame must not repopulate a disconnected session.
        transport, self.transport = self.transport, None
        self.target = None
        self.latest_state = None
        self.latest_health = None
        self.sim_info = None
        self.operator = None
        self.armed = False
        self.safety.set_armed(False)
        replay_task = self.replay_task
        self.replay_task = None
        self.replay_name = None
        if replay_task:
            replay_task.cancel()
            try:
                await replay_task
            except asyncio.CancelledError:
                pass
        if self.recorder.recording:
            self.recorder.stop()
            await self.broadcast({"type": "recording", "active": False})
        if transport:
            try:
                if was_armed:
                    await asyncio.wait_for(self._halt(transport), 1.0)
            except Exception:
                log.warning("Disconnecting without a stop acknowledgement", exc_info=True)
            await transport.close()
        await self.ssh.close()
        await self.broadcast({"type": "session", "connected": False, "armed": False})

    async def _zero_velocity(self) -> None:
        if self.transport:
            try:
                await self.transport.notify("robot.move", {"vx": 0, "vy": 0, "vyaw": 0})
                await self.broadcast({"type": "event", "level": "warn", "code": "WATCHDOG_ZERO", "message": "150 ms 看门狗已将速度归零"})
            except Exception:
                pass

    async def _halt(self, transport: RobotTransport | None = None) -> None:
        self.control_epoch += 1
        self._voice_review = None
        await self._cancel_voice_motion()
        transport = transport or self.transport
        if not transport:
            return
        try:
            await transport.notify("robot.move", {"vx": 0, "vy": 0, "vyaw": 0})
            # robotd dispatches only continuous intents without an id.
            result = await transport.request("robot.stop")
            if not isinstance(result, dict) or result.get("accepted") is not True:
                raise RuntimeError("未确认停止")
        except (OSError, RuntimeError) as exc:
            if self.transport is transport:
                self.armed = False
                self.operator = None
                self.safety.set_armed(False)
            await self.broadcast({"type": "event", "level": "error", "code": "STOP_FAILED",
                                  "message": f"未收到停车确认，请检查设备 · {exc}"})

    async def on_voice_event(self, event: dict[str, Any]) -> None:
        safe = {
            "source": "robot_voice",
            "request_id": str(event.get("request_id", ""))[:80],
            "text": str(event.get("text", ""))[:240],
            "intent": str(event.get("intent", ""))[:80],
            "status": str(event.get("status", "unknown"))[:40],
            "reason": str(event.get("reason", ""))[:240],
            "ts_ms": event.get("ts_ms"),
        }
        await self.broadcast({"type": "voice_event", **safe})

    async def _cancel_voice_motion(self) -> None:
        task, self.voice_motion_task = self.voice_motion_task, None
        if task and task is not asyncio.current_task() and not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            if self.transport and self.transport.connected:
                try:
                    await self.transport.notify("robot.move", {"vx": 0, "vy": 0, "vyaw": 0})
                except (ConnectionError, OSError):
                    pass

    def _voice_context_is_current(
        self, transport: RobotTransport | None, operator: WebSocket | None, epoch: int, request_id: str,
    ) -> bool:
        return (
            transport is not None and transport is self.transport and transport.connected
            and operator is not None and operator is self.operator and self.armed
            and epoch == self.control_epoch and request_id == self._voice_request_id
        )

    async def execute_voice(self, wav: bytes) -> dict[str, Any]:
        request_id = self._voice_request_id = str(uuid.uuid4())
        self._voice_review = None
        initial_transport = self.transport
        initial_operator = self.operator
        initial_epoch = self.control_epoch
        try:
            recognized = await asyncio.to_thread(self.voice.recognize_wav, wav)
        except (VoiceUnavailable, ValueError) as exc:
            if isinstance(exc, VoiceUnavailable):
                raise
            raise ValueError(str(exc)) from exc
        text = recognized["text"]
        action = self.voice_commands.parse(text, self.latest_state)
        response: dict[str, Any] = {"request_id": request_id, "text": text,
                                    "elapsed_ms": recognized["elapsed_ms"]}
        await self.broadcast({"type": "voice_event", "source": "host_voice", "request_id": request_id,
                              "text": text, "status": "recognized", "ts_ms": None})
        if action is None and (skill := self.voice_commands.suggest(text)):
            action = {"type": "suggest", "name": skill}
        await self._dispatch_voice(response, action, initial_transport, initial_operator, initial_epoch)
        return response

    async def _dispatch_voice(
        self, response: dict[str, Any], action: dict[str, Any] | None,
        initial_transport: RobotTransport | None, initial_operator: WebSocket | None, initial_epoch: int,
    ) -> None:
        request_id, text = response["request_id"], response["text"]
        if not text:
            response.update(status="unrecognized", reason="没听清，请再说一次")
        elif action is None:
            response.update(status="refused", reason=self.voice_commands.explain_miss(text))
        elif action.get("method") == "robot.stop":
            if initial_transport is not self.transport or not initial_transport or not initial_transport.connected:
                response.update(status="refused", reason="机器人未连接")
            else:
                await self._halt(initial_transport)
                response.update(status="completed", intent=action["name"])
        elif (initial_transport is not self.transport or initial_operator is not self.operator
              or initial_epoch != self.control_epoch or request_id != self._voice_request_id):
            response.update(status="refused", reason="识别期间操控状态发生变化，请重新说一次")
        elif not self.transport or not self.transport.connected:
            response.update(status="refused", reason="请先连接机器人或模拟器")
        elif not self.armed or self.operator is None:
            response.update(status="refused", reason="上位机尚未解锁操控")
        elif self.latest_state and self.latest_state.get("safety", {}).get("fallen"):
            response.update(status="refused", reason="机器人已跌倒，请先复位")
        elif self.latest_state and self.latest_state.get("paused"):
            response.update(status="refused", reason="仿真已暂停")
        elif self.latest_state and self.latest_state.get("skill"):
            response.update(status="refused", reason="当前动作尚未完成")
        elif action["name"] in SKILLS and (
            not self.latest_state or self.latest_state.get("seated") or self.latest_state.get("safety", {}).get("limp")
        ):
            response.update(status="refused", reason="请先确认已使能并站稳，再试这个动作")
        elif action["type"] == "suggest":
            skill = action["name"]
            self._voice_review = VoiceReview(request_id, text, skill, initial_epoch, time.monotonic() + REVIEW_SECONDS)
            asyncio.get_running_loop().call_later(REVIEW_SECONDS, self._expire_review, request_id)
            response.update(status="suggested", suggestion=skill, example=self.voice_commands.examples[skill],
                            review_ms=REVIEW_SECONDS * 1000)
        elif action["type"] == "noop":
            response.update(status="completed", intent=action["name"], reason="机器人已在目标姿态")
        else:
            await self._cancel_voice_motion()
            if not self._voice_context_is_current(initial_transport, initial_operator, initial_epoch, request_id):
                response.update(status="refused", reason="识别期间操控状态发生变化，请重新说一次")
            elif action["type"] == "move":
                vx, vy, vyaw, limited = self.safety.limit_move(**action["params"])
                await initial_transport.notify("robot.move", {"vx": vx, "vy": vy, "vyaw": vyaw})
                self.voice_motion_task = asyncio.create_task(
                    self._finish_voice_move(initial_transport, action["duration_ms"], request_id, text, action["name"]))
                response.update(status="started", intent=action["name"])
                if limited:
                    response["reason"] = "速度已按当前安全挡位限幅"
            else:
                result = await initial_transport.request(action["method"], action["params"])
                if isinstance(result, dict) and result.get("accepted") is False:
                    response.update(status="refused", intent=action["name"],
                                    reason=str(result.get("reason", "机器人拒绝了此指令")))
                else:
                    response.update(status="accepted", intent=action["name"])
        await self.broadcast({"type": "voice_event", "source": "host_voice", **response, "ts_ms": None})

    def _expire_review(self, request_id: str) -> None:
        if self._voice_review and self._voice_review.request_id == request_id:
            self._voice_review = None

    async def _review_voice(self, message: dict[str, Any], client: WebSocket) -> None:
        # Only the current operator can confirm. Never accept a skill name from
        # the UI, and consume the suggestion before the first await.
        review = self._voice_review
        if not review or review.request_id != message.get("request_id") or client is not self.operator:
            return
        self._voice_review = None
        response = {"request_id": review.request_id, "text": review.text}
        if message.get("confirm") is not True or time.monotonic() >= review.expires or review.epoch != self.control_epoch:
            await self.broadcast({"type": "voice_event", "source": "host_voice", **response,
                                  "status": "cancelled", "reason": "本次建议已取消"})
            return
        action = {"name": review.skill, "type": "rpc", "method": "robot.do", "params": {"skill": review.skill}}
        self.control_epoch += 1
        try:
            await self._dispatch_voice(response, action, self.transport, client, self.control_epoch)
        except Exception:
            log.exception("Confirmed voice skill failed")
            await self.broadcast({"type": "voice_event", "source": "host_voice", **response,
                                  "status": "refused", "reason": "没有收到动作确认，请检查连接和机器人状态"})

    async def _finish_voice_move(self, transport: RobotTransport, duration_ms: int,
                                 request_id: str, text: str, intent: str) -> None:
        try:
            deadline = asyncio.get_running_loop().time() + min(600, max(100, duration_ms)) / 1000
            while asyncio.get_running_loop().time() < deadline:
                await asyncio.sleep(.08)
                if transport is not self.transport or not transport.connected or not self.armed:
                    return
                vx, vy, vyaw, _ = self.safety.limit_move(*self.safety.last_command)
                await transport.notify("robot.move", {"vx": vx, "vy": vy, "vyaw": vyaw})
            if transport is self.transport and transport.connected:
                await transport.notify("robot.move", {"vx": 0, "vy": 0, "vyaw": 0})
                await self.broadcast({"type": "voice_event", "source": "host_voice", "request_id": request_id,
                                      "text": text, "intent": intent, "status": "completed", "ts_ms": None})
        except asyncio.CancelledError:
            return
        finally:
            if self.voice_motion_task is asyncio.current_task():
                self.voice_motion_task = None

    async def client_left(self, client: WebSocket) -> None:
        self.clients.discard(client)
        if client is self.operator:
            self.operator = None
            self.armed = False
            self.safety.set_armed(False)
            await self._halt()
            await self.broadcast(self.session())

    def session(self, client: WebSocket | None = None) -> dict[str, Any]:
        return {
            "type": "session", "target": self.target, "speed_gear": self.gear,
            "connected": bool(self.transport and self.transport.connected) or self.replay_task is not None,
            "armed": self.armed and (client is None or client is self.operator),
            "is_sim": bool(self.target and self.target["target_type"] == "sim"),
            "is_replay": self.replay_task is not None,
        }

    async def handle_ws_message(self, message: dict[str, Any], client: WebSocket | None = None) -> None:
        if not self.transport or not self.transport.connected or not self.target:
            return
        kind = message.get("type")
        method = str(message.get("method", ""))
        if kind == "rpc" and method == "robot.stop":
            self.control_epoch += 1
            if self.operator is not None and client is not self.operator:
                self.operator = None
                self.armed = False
                self.safety.set_armed(False)
            await self._halt()
            await self.broadcast(self.session())
            return
        if self.operator is not None and self.operator is not client:
            if client:
                await client.send_json({"type": "event", "level": "error", "code": "IN_USE",
                                        "message": "其他窗口正在操控，请先在该窗口锁定操控"})
            return
        if kind == "voice_review" and client is not None:
            await self._review_voice(message, client)
            return
        if kind == "rpc" and method.startswith("sim.") and self.target["target_type"] != "sim":
            return
        if kind == "rpc" and method in {"robot.move", "robot.head", "robot.pose", "robot.mouth"}:
            kind = method.split(".")[1]
            message = message.get("params", {})
        if self.operator is client and (
            (kind == "move" and any(message.get(axis, 0) for axis in ("vx", "vy", "vyaw")))
            or kind in {"head", "pose", "mouth"}
            or (kind == "rpc" and (method.startswith("sim.") or (
                method.startswith("robot.") and method not in {"robot.health", "robot.state", "robot.model"}
            )))
        ):
            self.control_epoch += 1
        if self.voice_motion_task and (
            kind in {"move", "arm", "head", "pose", "mouth"}
            or (kind == "rpc" and method not in {"robot.health", "robot.state", "robot.model"})
        ):
            await self._cancel_voice_motion()
        if kind in {"head", "move", "pose", "mouth"} or (kind == "rpc" and method.startswith("robot.")):
            if not self.armed and not (kind == "rpc" and method in {"robot.health", "robot.state", "robot.model"}):
                await self.broadcast({"type": "event", "level": "warn", "code": "NOT_ARMED", "message": "请先解锁操控"})
                return
        if kind == "arm":
            requested = message.get("armed") is True
            if requested != self.armed:
                self.control_epoch += 1
            if requested and not self.armed and (message.get("initialize") or message.get("enable")):
                transport = self.transport
                self.operator = client
                try:
                    commands = [("robot.enable", {"on": True})]
                    if message.get("initialize"):
                        commands.insert(0, ("robot.init", {}))
                    for command, params in commands:
                        result = await transport.request(command, params)
                        if self.transport is not transport or self.operator is not client:
                            return
                        if isinstance(result, dict) and result.get("accepted") is False:
                            raise RuntimeError(result.get("reason") or command)
                except Exception as exc:
                    if self.operator is client:
                        self.operator = None
                    if client:
                        await client.send_json({"type": "event", "level": "error", "code": "RPC_ERROR",
                                                "message": f"解锁失败，操控仍锁定 · {exc}"})
                    return
            self.operator = client if requested else None
            self.armed = requested
            self.safety.set_armed(requested)
            if not requested:
                await self._halt()
            await self.broadcast(self.session())
        elif kind == "gear":
            if message.get("gear") not in self.safety.LIMITS:
                return
            self.gear = message["gear"]
            self.safety.gear = self.gear
            await self.broadcast(self.session())
        elif kind == "move":
            move = message
            vx, vy, vyaw, limited = self.safety.limit_move(float(move.get("vx", 0)), float(move.get("vy", 0)), float(move.get("vyaw", 0)))
            await self.transport.notify("robot.move", {"vx": vx, "vy": vy, "vyaw": vyaw})
            self.recorder.append("move", {"vx": vx, "vy": vy, "vyaw": vyaw})
            if limited:
                await self.broadcast({"type": "event", "level": "warn", "code": "MOVE_LIMIT", "message": f"速度已限幅: {', '.join(limited)}"})
        elif kind == "head":
            await self.transport.notify("robot.head", {k: float(message.get(k, 0)) for k in ("neck_pitch", "head_pitch", "head_yaw", "head_roll")})
        elif kind == "pose":
            await self.transport.notify("robot.pose", {k: message.get(k, 0) for k in ("z", "roll", "pitch", "active")})
        elif kind == "mouth":
            await self.transport.notify("robot.mouth", {"open": float(message.get("open", 0))})
        elif kind == "rpc":
            if method == "robot.relax" and not bool(message.get("params", {}).get("confirm", False)):
                raise ValueError("robot.relax requires confirm=true")
            try:
                result = await self.transport.request(method, message.get("params", {}))
            except Exception as exc:
                await self.broadcast({"type": "event", "level": "error", "code": "RPC_ERROR", "message": f"{method} 失败: {exc}"})
                return
            await self.broadcast({"type": "rpc_result", "req_id": message.get("req_id"), "method": method, "data": result})
        elif kind == "record_start":
            path = self.recorder.start()
            await self.broadcast({"type": "recording", "active": True, "path": str(path)})
        elif kind == "record_stop":
            self.recorder.stop()
            await self.broadcast({"type": "recording", "active": False})


gateway = Gateway()


@asynccontextmanager
async def lifespan(app: FastAPI):
    try:
        yield
    finally:
        await gateway.disconnect()
        await gateway.safety.stop()


app = FastAPI(title="Microduck Control Station Gateway", version="0.1.0", lifespan=lifespan)


@app.get("/api/targets")
async def targets() -> list[dict[str, Any]]:
    return [
        {"id": "local-sim", "label": "本地模拟器", "target_type": "sim", "host": "127.0.0.1", "port": SIM_PORT},
        {"id": "real-robot", "label": "真实 Microduck", "target_type": "real_ssh", "host": ROBOT_HOST, "port": 9876, "ssh_user": ROBOT_USER},
    ]


@app.get("/api/voice/status")
async def voice_status() -> dict[str, Any]:
    return microphone_status()


@app.post("/api/voice/recognize")
async def voice_recognize(request: Request) -> dict[str, Any]:
    origin = request.headers.get("origin")
    if origin and urlsplit(origin).hostname not in {"127.0.0.1", "localhost", "::1"}:
        raise HTTPException(status_code=403, detail="语音识别只接受本机页面")
    if request.headers.get("content-type", "").split(";")[0].strip() != "audio/wav":
        raise HTTPException(status_code=415, detail="请提供 WAV 格式的麦克风音频")
    limit = 44 + int(MAX_SECONDS * SAMPLE_RATE * 2) + 4096
    payload = bytearray()
    async for chunk in request.stream():
        if len(payload) + len(chunk) > limit:
            raise HTTPException(status_code=413, detail="录音最长为 8 秒")
        payload.extend(chunk)
    try:
        return await gateway.execute_voice(bytes(payload))
    except VoiceUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        log.exception("Voice command failed")
        raise HTTPException(status_code=502, detail="语音指令执行失败，请查看上位机事件") from exc


@app.get("/api/status")
async def status() -> dict[str, Any]:
    return {"connected": (gateway.transport is not None and gateway.transport.connected) or gateway.replay_task is not None, "target": gateway.target, "armed": gateway.armed, "gear": gateway.gear, "state": gateway.latest_state, "replay": gateway.replay_name}


@app.get("/api/diagnostics")
async def diagnostics() -> dict[str, Any]:
    state = gateway.latest_state or {}
    health: dict[str, Any] | None = gateway.latest_health
    if gateway.transport and gateway.transport.connected:
        try:
            health = await gateway.transport.request("robot.health", timeout=1.0)
            gateway.latest_health = health
        except Exception as exc:
            health = {"healthy": False, "reason": str(exc)}
    sim = gateway.sim_info
    if gateway.transport and gateway.transport.connected and gateway.target and gateway.target.get("target_type") == "sim":
        try:
            sim = await gateway.transport.request("sim.info", timeout=1.0)
            gateway.sim_info = sim
        except Exception:
            pass
    return {
        "connected": (gateway.transport is not None and gateway.transport.connected) or gateway.replay_task is not None,
        "target": gateway.target,
        "health": health,
        "sim": sim,
        "safety": state.get("safety"),
        "loop": state.get("loop"),
        "recording": gateway.recorder.recording,
        "replay": gateway.replay_name,
    }


@app.post("/api/session/connect")
async def connect(request: ConnectRequest) -> dict[str, Any]:
    try:
        return await gateway.connect(request)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.post("/api/session/disconnect")
async def disconnect() -> dict[str, bool]:
    await gateway.disconnect()
    return {"ok": True}


@app.post("/api/recordings/start")
async def recording_start() -> dict[str, str]:
    if not gateway.transport or not gateway.transport.connected:
        raise HTTPException(status_code=409, detail="请先连接机器人或模拟器")
    path = gateway.recorder.start()
    await gateway.broadcast({"type": "recording", "active": True, "path": str(path)})
    return {"path": str(path)}


@app.post("/api/recordings/stop")
async def recording_stop() -> dict[str, bool]:
    gateway.recorder.stop()
    await gateway.broadcast({"type": "recording", "active": False})
    return {"ok": True}


@app.get("/api/recordings")
async def recordings() -> list[dict[str, Any]]:
    return gateway.recorder.list_recordings()


@app.post("/api/replay/start")
async def replay_start(payload: dict[str, Any] = Body(default={})) -> dict[str, Any]:
    try:
        speed = float(payload.get("speed", 1.0))
        if not math.isfinite(speed):
            raise ValueError("无效的回放速度")
        return await gateway.start_replay(str(payload.get("name", "")), speed)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/replay/stop")
async def replay_stop() -> dict[str, bool]:
    if gateway.replay_task:
        await gateway.disconnect()
    return {"ok": True}


@app.get("/api/assets/robot_tree.json")
async def robot_tree() -> Any:
    path = Path(__file__).resolve().parents[4] / "assets" / "studio_3d" / "robot_tree.json"
    if not path.exists():
        raise HTTPException(status_code=404, detail="robot tree asset has not been generated")
    return json.loads(path.read_text(encoding="utf-8"))


@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket) -> None:
    origin = websocket.headers.get("origin")
    if origin and urlsplit(origin).hostname not in {"127.0.0.1", "localhost", "::1"}:
        await websocket.close(code=1008)
        return
    await websocket.accept()
    gateway.clients.add(websocket)
    try:
        await websocket.send_json(gateway.session(websocket))
        if gateway.latest_state and (gateway.transport or gateway.replay_task):
            await websocket.send_json({"type": "state", "ts_ms": int(gateway.latest_state.get("t", 0) * 1000), "data": gateway.latest_state})
        while True:
            await gateway.handle_ws_message(await websocket.receive_json(), websocket)
    except WebSocketDisconnect:
        pass
    except Exception as exc:
        await gateway.broadcast({"type": "event", "level": "error", "code": "WS_ERROR", "message": str(exc)})
    finally:
        await gateway.client_left(websocket)


FRONTEND_DIST = Path(__file__).resolve().parents[3] / "frontend" / "dist"
EMOTIONS = Path(__file__).resolve().parents[4] / "microduck" / "robotd" / "emotions"
if EMOTIONS.is_dir():
    app.mount("/api/emotions", StaticFiles(directory=EMOTIONS), name="emotions")

if FRONTEND_DIST.exists():
    app.mount("/assets", StaticFiles(directory=FRONTEND_DIST / "assets"), name="assets")

    @app.get("/{path:path}")
    async def frontend(path: str) -> FileResponse:
        return FileResponse(FRONTEND_DIST / "index.html")


def run() -> None:
    import uvicorn

    uvicorn.run("studio_backend.main:app", host="127.0.0.1", port=8765, reload=False)
