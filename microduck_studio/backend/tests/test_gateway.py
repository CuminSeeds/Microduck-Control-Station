import asyncio
import json
from dataclasses import replace
from unittest.mock import Mock

import pytest

from studio_backend.main import Gateway
from studio_backend.models import ConnectRequest
from studio_backend.recorder import SessionRecorder
from studio_backend.watchdog import SafetyGate


class Client:
    def __init__(self):
        self.messages = []

    async def send_json(self, message):
        self.messages.append(message)


class Transport:
    connected = True

    def __init__(self):
        self.commands = []

    async def notify(self, name, params=None):
        self.commands.append((name, params))

    async def request(self, name, params=None):
        await self.notify(name, params)
        return {"accepted": True}

    async def close(self):
        self.connected = False


def setup_gateway(tmp_path):
    gateway = Gateway()
    gateway.recorder = SessionRecorder(tmp_path)
    gateway.target = {"target_type": "sim"}
    gateway.transport = Transport()
    owner, observer = Client(), Client()
    gateway.clients.update((owner, observer))
    return gateway, owner, observer


async def start_voice_review(tmp_path):
    gateway, owner, observer = setup_gateway(tmp_path)
    await gateway.handle_ws_message({"type": "arm", "armed": True}, owner)
    gateway.latest_state = {"seated": False, "safety": {"fallen": False, "limp": False}}
    gateway.voice.recognize_wav = Mock(return_value={"text": "钱滚", "elapsed_ms": 35})
    result = await gateway.execute_voice(b"audio")
    assert result["text"] == "钱滚" and result["status"] == "suggested"
    assert result["suggestion"] == "roulade" and result["example"] == "翻个跟头"
    assert result["review_ms"] == 10000
    assert not gateway.transport.commands
    review = {"type": "voice_review", "request_id": result["request_id"], "confirm": True}
    return gateway, owner, observer, review


def test_voice_confirmation_is_operator_only_one_shot_and_uses_server_skill(tmp_path):
    async def run():
        gateway, owner, observer, review = await start_voice_review(tmp_path)
        await gateway.handle_ws_message(review, observer)
        await gateway.handle_ws_message({**review, "request_id": "stale"}, owner)
        assert not gateway.transport.commands
        await gateway.handle_ws_message({**review, "skill": "kick_left"}, owner)
        await gateway.handle_ws_message(review, owner)
        assert gateway.transport.commands == [("robot.do", {"skill": "roulade"})]
        for client in (owner, observer):
            assert client.messages[-1]["status"] == "accepted"
            assert client.messages[-1]["intent"] == "roulade"
            assert client.messages[-1]["request_id"] == review["request_id"]
    asyncio.run(run())


@pytest.mark.parametrize("change", [
    "cancel", "timeout", "lock", "stop", "new_voice", "move", "paused", "seated", "fallen", "limp", "busy",
])
def test_voice_confirmation_revalidates_session_and_robot(tmp_path, change):
    async def run():
        gateway, owner, _, review = await start_voice_review(tmp_path)
        send = gateway.handle_ws_message
        if change == "cancel":
            await send({**review, "confirm": False}, owner)
        elif change == "timeout":
            gateway._voice_review = replace(gateway._voice_review, expires=0)
        elif change == "lock":
            await send({"type": "arm", "armed": False}, owner)
            await send({"type": "arm", "armed": True}, owner)
        elif change == "stop":
            await send({"type": "rpc", "method": "robot.stop"}, owner)
        elif change == "new_voice":
            await gateway.execute_voice(b"new audio")
        elif change == "move":
            await send({"type": "move", "vx": .1}, owner)
        elif change in {"paused", "seated"}:
            gateway.latest_state[change] = True
        elif change in {"fallen", "limp"}:
            gateway.latest_state["safety"][change] = True
        elif change == "busy":
            gateway.latest_state["skill"] = "kick_left"
        await send(review, owner)
        assert "robot.do" not in [name for name, _ in gateway.transport.commands]
    asyncio.run(run())


@pytest.mark.parametrize("stop", ["close", "other_stop"])
def test_operator_is_exclusive_and_disarmed(tmp_path, stop):
    async def run():
        gateway, owner, observer = setup_gateway(tmp_path)
        send = gateway.handle_ws_message
        await send({"type": "arm", "armed": True, "initialize": True}, owner)
        assert owner.messages[-1]["armed"] and not observer.messages[-1]["armed"]
        await send({"type": "arm", "armed": True}, observer)
        await send({"type": "move", "vx": .15}, observer)
        assert [name for name, _ in gateway.transport.commands] == ["robot.init", "robot.enable"]
        await send({"type": "rpc", "method": "robot.move", "params": {"vx": 10}}, owner)
        assert gateway.transport.commands[-1][1]["vx"] == .2
        if stop == "close":
            await gateway.client_left(owner)
        else:
            await send({"type": "rpc", "method": "robot.stop"}, observer)
        await send({"type": "move", "vx": .15}, owner)
        assert not gateway.armed and gateway.operator is None
        assert gateway.transport.commands[-2:] == [
            ("robot.move", {"vx": 0, "vy": 0, "vyaw": 0}), ("robot.stop", None)]
    asyncio.run(run())


def test_failed_init_does_not_enable(tmp_path):
    async def run():
        gateway, owner, _ = setup_gateway(tmp_path)

        async def reject(name, params):
            assert name == "robot.init"
            return {"accepted": False, "reason": "offline"}

        gateway.transport.request = reject
        await gateway.handle_ws_message({"type": "arm", "armed": True, "initialize": True}, owner)
        assert not gateway.armed and gateway.operator is None
        assert "offline" in owner.messages[-1]["message"]
    asyncio.run(run())


def test_robot_stop_uses_request_and_locks_on_refusal(tmp_path):
    async def run():
        gateway, owner, _ = setup_gateway(tmp_path)
        await gateway.handle_ws_message({"type": "arm", "armed": True}, owner)

        async def reject(name):
            assert name == "robot.stop"
            return {"accepted": False}

        gateway.transport.request = reject
        await gateway.handle_ws_message({"type": "rpc", "method": "robot.stop"}, owner)
        assert not gateway.armed and gateway.operator is None
        assert any(msg.get("code") == "STOP_FAILED" for msg in owner.messages)
    asyncio.run(run())


def test_recording_and_replay(tmp_path):
    async def run():
        gateway, _, _ = setup_gateway(tmp_path)
        recorder = gateway.recorder
        first = recorder.start()
        assert first == recorder.start()
        recorder.append("state", {"t": .02})
        await gateway.disconnect()
        second = recorder.start()
        assert second != first and first.stat().st_size > 0
        recorder.stop()
        second.write_text('[]\n{bad\n{"kind":"state","data":{"t":"bad"}}\n')
        assert recorder.load_states(second.name)[0][0] == 0.0
        with pytest.raises(ValueError):
            recorder.load_states("../" + first.name)
        await gateway.start_replay(first.name)
        await gateway.replay_task
        assert not gateway.session()["connected"] and not gateway.replay_name
        assert gateway.target is None
    asyncio.run(run())


def test_recorder_avoids_name_collision_when_clock_repeats(tmp_path, monkeypatch):
    import studio_backend.recorder as recorder_module

    class FrozenInstant:
        def strftime(self, _format):
            return "20261228T080000.000000Z"

    class FrozenClock:
        @staticmethod
        def now(_timezone):
            return FrozenInstant()

    monkeypatch.setattr(recorder_module, "datetime", FrozenClock)
    recorder = SessionRecorder(tmp_path)
    first = recorder.start()
    recorder.stop()
    second = recorder.start()
    recorder.stop()
    assert first != second
    assert first.exists() and second.exists()


def test_watchdog():
    async def run():
        halted = asyncio.Event()

        async def stop():
            halted.set()

        safety = SafetyGate(stop)
        safety.set_armed(True)
        safety.start()
        try:
            with pytest.raises(ValueError):
                safety.limit_move(float("nan"), 0, 0)
            safety.limit_move(.1, 0, 0)
            await asyncio.wait_for(halted.wait(), 1)
            assert not any(safety.last_command)
        finally:
            await safety.stop()
    asyncio.run(run())


def test_telemetry_disconnect_clears_live_state(tmp_path):
    async def run():
        close, subscribed = asyncio.Event(), asyncio.Event()

        async def serve(reader, writer):
            try:
                while raw := await reader.readline():
                    msg = json.loads(raw)
                    if "id" not in msg:
                        continue
                    result = {"api_version": 79, "accepted": True}
                    writer.write((json.dumps({"id": msg["id"], "result": result}) + "\n").encode())
                    if msg["method"] == "robot.subscribe":
                        writer.write(b'{"method":"robot.state","params":{"t":0.5}}\n')
                        await writer.drain()
                        subscribed.set()
                        await close.wait()
                        return
            finally:
                writer.close()

        gateway = Gateway()
        gateway.recorder = SessionRecorder(tmp_path)
        async with await asyncio.start_server(serve, "127.0.0.1", 0) as server:
            port = server.sockets[0].getsockname()[1]
            try:
                await gateway.connect(ConnectRequest(port=port))
                await asyncio.wait_for(subscribed.wait(), 1)
                gateway.recorder.start()
                with pytest.raises(ValueError):
                    await gateway.start_replay("missing.jsonl")
                assert gateway.latest_state == {"t": .5}
                close.set()
                async with asyncio.timeout(2):
                    while gateway.target is not None:
                        await asyncio.sleep(.01)
                assert not gateway.recorder.recording
                assert not gateway.session()["connected"] and gateway.latest_state is None
                await gateway.on_state({"t": 1.0})
                assert gateway.latest_state is None
            finally:
                close.set()
                await gateway.disconnect()
                await gateway.safety.stop()
    asyncio.run(run())
