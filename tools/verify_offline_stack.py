from __future__ import annotations

import argparse
import json
import socket
import sys
import time
from typing import Any


class RpcClient:
    def __init__(self, host: str, port: int) -> None:
        self.sock = socket.create_connection((host, port), timeout=3.0)
        self.sock.settimeout(3.0)
        self.file = self.sock.makefile("rwb")
        self.seq = 0

    def close(self) -> None:
        try:
            self.file.close()
        finally:
            self.sock.close()

    def call(self, method: str, params: dict[str, Any] | None = None) -> Any:
        self.seq += 1
        request = {"jsonrpc": "2.0", "id": str(self.seq), "method": method, "params": params or {}}
        self.file.write((json.dumps(request, separators=(",", ":")) + "\n").encode())
        self.file.flush()
        while True:
            raw = self.file.readline()
            if not raw:
                raise RuntimeError("simulator closed the connection")
            message = json.loads(raw)
            if str(message.get("id")) != str(self.seq):
                continue
            if "error" in message:
                raise RuntimeError(message["error"].get("message", "RPC error"))
            return message.get("result")


def assert_state(state: dict[str, Any], label: str) -> None:
    safety = state.get("safety", {})
    if safety.get("fallen"):
        raise AssertionError(f"{label}: simulator reported Fallen")
    gravity = safety.get("gravity", [0, 0, 0])
    rolling = label == "roulade" and state.get("policy") == "roulade"
    if len(gravity) != 3 or (gravity[2] > -0.5 and not rolling):
        raise AssertionError(f"{label}: invalid gravity {gravity}")


def wait_until_stable(client: RpcClient, seconds: float, label: str) -> list[dict[str, Any]]:
    end = time.monotonic() + seconds
    samples: list[dict[str, Any]] = []
    while time.monotonic() < end:
        state = client.call("robot.state")
        assert_state(state, label)
        samples.append(state)
        time.sleep(0.1)
    if not samples:
        raise AssertionError(f"{label}: no state samples")
    return samples


def check_skill(client: RpcClient, skill: str) -> None:
    client.call("robot.do", {"skill": skill})
    end = time.monotonic() + 12.0
    inverted = False
    mouth_peak = 0.0
    while time.monotonic() < end:
        state = client.call("robot.state")
        assert_state(state, skill)
        inverted |= state["safety"]["gravity"][2] > 0.85
        mouth_peak = max(mouth_peak, state["joints"][9])
        if not state.get("skill"):
            if skill == "roulade" and (not inverted or state["safety"]["gravity"][2] > -0.85):
                raise AssertionError("roulade: expected inversion followed by an upright recovery")
            if skill in {"ground_pick", "yes", "no"} and mouth_peak < 0.12:
                raise AssertionError(f"{skill}: jaw did not open")
            if skill in {"kick_left", "kick_right"}:
                result = state.get("last_kick") or {}
                if result.get("skill") != skill or result.get("height_m", 0) < 0.03:
                    raise AssertionError(f"{skill}: no clear foot lift, result={result}")
                print(f"{skill} peak foot height {result['height_m'] * 100:.1f} cm")
            return
        time.sleep(0.04)
    raise AssertionError(f"{skill}: did not finish")


def main() -> int:
    parser = argparse.ArgumentParser(description="Offline Microduck simulator regression")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=9877)
    args = parser.parse_args()
    client: RpcClient | None = None
    simulator = False
    try:
        client = RpcClient(args.host, args.port)
        hello = client.call("hello", {"api_version": 79, "client": "offline-regression"})
        if not hello or hello.get("api_version") != 79:
            raise AssertionError(f"unexpected hello response {hello}")
        if hello.get("server") != "microduck-sim" or "sim" not in hello.get("capabilities", []):
            raise AssertionError("refusing to run motion tests on a non-simulator endpoint")
        info = client.call("sim.info")
        if info.get("paused") or not info.get("bam_enabled"):
            raise AssertionError("expected a running simulator with BAM enabled")
        simulator = True
        client.call("robot.init")
        client.call("robot.enable", {"on": True})
        before = client.call("robot.state")
        assert_state(before, "stand")
        client.call("robot.move", {"vx": 0.2, "vy": 0.0, "vyaw": 0.0})
        walking = wait_until_stable(client, 2.0, "walking")
        dx = walking[-1]["odom"]["position"][0] - before["odom"]["position"][0]
        if dx < 0.05:
            raise AssertionError(f"walking: odometry moved only {dx:.3f} m")
        client.call("robot.move", {"vx": 0.0, "vy": 0.0, "vyaw": 0.0})
        for skill in ("sit_toggle", "sit_toggle", "ground_pick", "kick_left", "kick_right", "roulade", "yes", "no"):
            check_skill(client, skill)
        client.call("sim.reset", {"keyframe": "STAND"})
        health = client.call("robot.health")
        if health.get("fallen"):
            raise AssertionError("health endpoint reports Fallen after reset")
        print("OFFLINE REGRESSION PASSED")
        print("movement, sit/stand, ground_pick, kicks, forward roll and expressions passed")
        return 0
    except (OSError, RuntimeError, AssertionError) as exc:
        print(f"OFFLINE REGRESSION FAILED: {exc}", file=sys.stderr)
        return 1
    finally:
        if client is not None:
            if simulator:
                try:
                    client.call("robot.stop")
                except (OSError, RuntimeError):
                    pass
            client.close()


if __name__ == "__main__":
    raise SystemExit(main())
