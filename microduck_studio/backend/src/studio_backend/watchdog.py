from __future__ import annotations

import asyncio
import math
import time
from typing import Awaitable, Callable


class SafetyGate:
    """Monitor-only by default, with a 150 ms dead-man timer."""

    LIMITS = {
        "slow": (0.20, 0.15, 0.50),
        "normal": (0.30, 0.25, 0.80),
        "fast": (0.40, 0.30, 1.20),
    }

    def __init__(self, zero_velocity: Callable[[], Awaitable[None]]):
        self.zero_velocity = zero_velocity
        self.armed = False
        self.gear = "slow"
        self.last_heartbeat = 0.0
        self.last_command = (0.0, 0.0, 0.0)
        self._task: asyncio.Task[None] | None = None

    def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._watch())

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None

    def set_armed(self, value: bool) -> None:
        self.armed = bool(value)
        if not self.armed:
            self.last_command = (0.0, 0.0, 0.0)

    def limit_move(self, vx: float, vy: float, vyaw: float) -> tuple[float, float, float, list[str]]:
        cap_x, cap_y, cap_yaw = self.LIMITS[self.gear]
        limited = []
        values = [vx, vy, vyaw]
        caps = [cap_x, cap_y, cap_yaw]
        result = []
        for value, cap, name in zip(values, caps, ("vx", "vy", "vyaw")):
            if not math.isfinite(value):
                raise ValueError("速度必须为有限数值")
            clipped = max(-cap, min(cap, float(value)))
            if clipped != value:
                limited.append(name)
            result.append(clipped)
        self.last_heartbeat = time.monotonic()
        self.last_command = tuple(result)
        return result[0], result[1], result[2], limited

    async def _watch(self) -> None:
        while True:
            await asyncio.sleep(0.025)
            if self.armed and any(abs(v) > 1e-5 for v in self.last_command) and time.monotonic() - self.last_heartbeat > 0.150:
                self.last_command = (0.0, 0.0, 0.0)
                await self.zero_velocity()
