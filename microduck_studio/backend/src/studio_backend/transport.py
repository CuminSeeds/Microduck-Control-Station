from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import Awaitable, Callable
from typing import Any


Lane = tuple[asyncio.StreamReader, asyncio.StreamWriter]
StateCallback = Callable[[dict[str, Any]], Awaitable[None]]
VoiceCallback = Callable[[dict[str, Any]], Awaitable[None]]
HELLO = {"api_version": 79, "client": "microduck-control-station"}


class RobotTransport:
    """One NDJSON connection for telemetry, another for commands."""

    def __init__(self, host: str, port: int, on_state: StateCallback | None = None,
                 on_lost: Callable[[RobotTransport], Awaitable[None]] | None = None,
                 on_voice_event: VoiceCallback | None = None):
        self.host = host
        self.port = port
        self.on_state = on_state
        self.on_lost = on_lost
        self.on_voice_event = on_voice_event
        self.telemetry: Lane | None = None
        self.command: Lane | None = None
        self._command_lock = asyncio.Lock()
        self._telemetry_task: asyncio.Task[None] | None = None
        self.connected = False

    async def connect(self, subscribe_hz: int = 50) -> dict[str, Any]:
        try:
            async with asyncio.timeout(8):
                self.command = await asyncio.open_connection(self.host, self.port)
                hello = await self.request("hello", HELLO)
                if hello.get("api_version") != HELLO["api_version"]:
                    raise RuntimeError("机器人协议版本不匹配，需要 API 79")
                self.telemetry = await asyncio.open_connection(self.host, self.port)
                await self._exchange(self.telemetry, "hello", HELLO)
                subscription = await self._exchange(self.telemetry, "robot.subscribe", {"hz": subscribe_hz})
                if not subscription.get("accepted"):
                    raise RuntimeError(subscription.get("unavailable") or "遥测订阅被拒绝")
                self.connected = True
                self._telemetry_task = asyncio.create_task(self._read_telemetry(self.telemetry))
                return hello
        except (Exception, asyncio.CancelledError):
            await self.close()
            raise

    async def close(self) -> None:
        self.connected = False
        task, self._telemetry_task = self._telemetry_task, None
        if task and task is not asyncio.current_task():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        lanes = (self.telemetry, self.command)
        self.telemetry = self.command = None
        for lane in lanes:
            if lane:
                lane[1].close()
                try:
                    await asyncio.wait_for(lane[1].wait_closed(), 1)
                except (OSError, TimeoutError):
                    pass

    @staticmethod
    async def _write(lane: Lane, payload: dict[str, Any]) -> None:
        lane[1].write((json.dumps(payload, separators=(",", ":"), allow_nan=False) + "\n").encode())
        await lane[1].drain()

    @staticmethod
    async def _read(lane: Lane) -> dict[str, Any]:
        raw = await lane[0].readline()
        if not raw:
            raise ConnectionError("机器人连接已关闭")
        return json.loads(raw)

    async def _exchange(self, lane: Lane, method: str, params: dict[str, Any]) -> Any:
        request_id = str(uuid.uuid4())
        await self._write(lane, {"jsonrpc": "2.0", "id": request_id, "method": method, "params": params})
        while True:
            response = await self._read(lane)
            # A first state can precede the subscription reply, and a late
            # reply from a timed-out command may still be in the stream.
            if response.get("id") != request_id:
                continue
            if "error" in response:
                raise RuntimeError(response["error"].get("message", "RPC error"))
            return response.get("result")

    async def request(self, method: str, params: dict[str, Any] | None = None, timeout: float = 2.0) -> Any:
        try:
            async with asyncio.timeout(timeout), self._command_lock:
                if not self.command:
                    raise ConnectionError("机器人未连接")
                return await self._exchange(self.command, method, params or {})
        except TimeoutError as exc:
            raise TimeoutError(f"{method} 响应超时") from exc

    async def notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        # Write the whole line before yielding. Stop/heartbeat notifications
        # must not wait for a pending diagnostics reply.
        if self.command:
            await self._write(self.command, {"jsonrpc": "2.0", "method": method, "params": params or {}})

    async def _read_telemetry(self, lane: Lane) -> None:
        try:
            while self.connected:
                message = await asyncio.wait_for(self._read(lane), 3)
                if self.command is None or self.command[0].at_eof():
                    raise ConnectionError("指令连接已关闭")
                if message.get("method") == "robot.state" and self.on_state:
                    await self.on_state(message.get("params", {}))
                elif message.get("method") == "robot.voice.event" and self.on_voice_event:
                    await self.on_voice_event(message.get("params", {}))
        except asyncio.CancelledError:
            return
        except Exception:
            self.connected = False
            if self.on_lost:
                await self.on_lost(self)
