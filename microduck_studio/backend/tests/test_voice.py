from __future__ import annotations

import array
import asyncio
import io
import wave
from unittest.mock import Mock

import pytest

from studio_backend.main import Gateway
from studio_backend.recorder import SessionRecorder
from studio_backend.voice import OfflineRecognizer, VoiceCommands


def make_wav(seconds: float = 0.3, sample_rate: int = 16_000, channels: int = 1) -> bytes:
    samples = array.array("h", [0] * int(seconds * sample_rate * channels))
    stream = io.BytesIO()
    with wave.open(stream, "wb") as output:
        output.setnchannels(channels)
        output.setsampwidth(2)
        output.setframerate(sample_rate)
        output.writeframes(samples.tobytes())
    return stream.getvalue()


def test_supported_voice_commands_are_bounded_and_explicit():
    commands = VoiceCommands()
    assert commands.parse("小鸭小鸭，停下！", None) == {
        "name": "stop", "type": "rpc", "method": "robot.stop", "params": {},
    }
    assert commands.parse("站起来", {"seated": True})["params"] == {"skill": "sit_toggle"}
    assert commands.parse("坐下", {"seated": True})["type"] == "noop"
    movement = commands.parse("向前走", None)
    assert movement["type"] == "move"
    assert movement["duration_ms"] == 700
    assert 0 < movement["params"]["vx"] <= 0.20
    assert commands.parse("重启电机", None) is None
    assert commands.parse("随便做点什么", None) is None


@pytest.mark.parametrize(("phrase", "intent"), [
    ("向前", "forward"),
    ("麻烦你往前走一下", "forward"),
    ("小鸭小鸭，请你现在往后退一点", "backward"),
    ("请帮我往左转一下", "turn_left"),
    ("鸭鸭，叫一下", "chirp"),
    ("别动吧", "stop"),
])
def test_voice_commands_accept_common_aliases_and_polite_wrappers(phrase, intent):
    result = VoiceCommands().parse(phrase, None)
    assert result is not None
    assert result["name"] == intent


@pytest.mark.parametrize(("phrase", "skill"), [
    ("前滚翻", "roulade"),
    ("小鸭，给我来一个前滚翻吧", "roulade"),
    ("能不能给我表演一个前滚翻", "roulade"),
    ("往前翻个跟头", "roulade"),
    ("翻个跟头", "roulade"),
    ("啄取", "ground_pick"),
    ("卓取", "ground_pick"),
    ("劫取", "ground_pick"),
    ("拾取", "ground_pick"),
    ("捡起来", "ground_pick"),
    ("左踢", "kick_left"),
    ("左脚踢一下", "kick_left"),
    ("右踢", "kick_right"),
])
def test_voice_commands_map_simulator_skills(phrase, skill):
    result = VoiceCommands().parse(phrase, None)
    assert result == {
        "name": skill, "type": "rpc", "method": "robot.do", "params": {"skill": skill},
    }


@pytest.mark.parametrize(("text", "skill"), [
    ("钱滚", "roulade"),
    ("前滚", "roulade"),
    ("小鸭，来个钱滚翻吧", "roulade"),
    ("请你表演前滚饭", "roulade"),
    ("潜滚番", "roulade"),
    ("桌取", "ground_pick"),
    ("捡起莱", "ground_pick"),
    ("左提", "kick_left"),
    ("用右脚提一下", "kick_right"),
])
def test_phonetic_matches_are_suggestions_only(text, skill):
    commands = VoiceCommands()
    assert commands.parse(text, None) is None
    assert commands.suggest(text) == skill
    assert commands.parse(commands.examples[skill], None)["name"] == skill


@pytest.mark.parametrize("text", [
    "卢", "钱", "滚", "做题", "钱滚以后左踢", "左踢右踢", "不要钱滚翻", "别前滚",
    "我不想看你前滚翻", "前滚翻还是左踢", "开门", "不要前滚翻", "说说前滚翻是什么",
])
def test_ambiguous_text_is_not_actionable(text):
    commands = VoiceCommands()
    assert commands.parse(text, None) is None
    assert commands.suggest(text) is None


@pytest.mark.parametrize(("text", "feedback"), [
    ("劢取", "捡起来"), ("做<unk>", "左脚踢一下"), ("不要钱滚翻", "否定词"),
    ("向前走然后右转", "一个动作"), ("左脚<unk>", "左脚踢一下"),
])
def test_unclear_audio_has_contextual_feedback(text, feedback):
    commands = VoiceCommands()
    assert commands.parse(text, None) is None
    assert commands.suggest(text) is None
    assert feedback in commands.explain_miss(text)


def test_offline_decoder_supplies_final_context_without_shortening_the_recording():
    recognizer = OfflineRecognizer()
    model = recognizer._recognizer = Mock()
    model.is_ready.side_effect = [True, False]
    model.get_result.return_value = "前滚翻"
    payload = make_wav(8.0)[:-2] + b"\x00\x40"
    assert recognizer.recognize_wav(payload)["text"] == "前滚翻"
    stream = model.create_stream.return_value
    rate, samples = stream.accept_waveform.call_args.args
    assert rate == 16000
    assert samples.index(0.5) >= rate * 8 - 1
    assert samples[-rate:] == [0.0] * rate
    stream.input_finished.assert_called_once()
    model.decode_stream.assert_called_once_with(stream)


@pytest.mark.parametrize("phrase", [
    "不要向前走",
    "别往后退",
    "向前走然后右转",
    "请你大概往前走到桌子旁边",
])
def test_voice_command_matching_rejects_negation_and_compound_or_open_ended_text(phrase):
    assert VoiceCommands().parse(phrase, None) is None


def test_single_ambiguous_asr_character_does_not_trigger_a_skill():
    assert VoiceCommands().parse("卢", None) is None


def test_gateway_explains_when_asr_only_hears_one_character():
    class Recognizer:
        def recognize_wav(self, _payload):
            return {"text": "卢", "elapsed_ms": 8}

    async def run():
        gateway = Gateway()
        gateway.voice = Recognizer()
        result = await gateway.execute_voice(b"in-memory wav")
        assert result["status"] == "refused"
        assert "只听清“卢”" in result["reason"]
        assert "未执行" in result["reason"]

    asyncio.run(run())


@pytest.mark.parametrize("payload", [b"", b"not a wav", make_wav(0.1), make_wav(0.3, 8_000), make_wav(0.3, channels=2)])
def test_wav_input_validation(payload):
    recognizer = OfflineRecognizer()
    with pytest.raises(ValueError):
        recognizer.recognize_wav(payload)


def test_gateway_executes_host_voice_through_existing_operator_gate(tmp_path):
    class Client:
        def __init__(self):
            self.messages = []

        async def send_json(self, message):
            self.messages.append(message)

    class Transport:
        connected = True

        def __init__(self):
            self.commands = []

        async def notify(self, method, params=None):
            self.commands.append((method, params))

        async def request(self, method, params=None):
            self.commands.append((method, params))
            return {"accepted": True}

    class Recognizer:
        def recognize_wav(self, _payload):
            return {"text": "站起来", "elapsed_ms": 12}

    async def run():
        gateway = Gateway()
        gateway.recorder = SessionRecorder(tmp_path)
        gateway.transport = Transport()
        gateway.operator = Client()
        gateway.clients.add(gateway.operator)
        gateway.armed = True
        gateway.safety.set_armed(True)
        gateway.latest_state = {"seated": True}
        gateway.voice = Recognizer()
        result = await gateway.execute_voice(b"in-memory wav")
        assert result["status"] == "accepted"
        assert gateway.transport.commands == [
            ("robot.do", {"skill": "sit_toggle"}),
        ]
        assert [m["status"] for m in gateway.operator.messages if m.get("type") == "voice_event"] == [
            "recognized", "accepted",
        ]

    asyncio.run(run())


def test_recognition_cannot_execute_after_control_session_changes(tmp_path):
    class Client:
        async def send_json(self, _message):
            pass

    class Transport:
        connected = True

        def __init__(self):
            self.commands = []

        async def notify(self, method, params=None):
            self.commands.append((method, params))

        async def request(self, method, params=None):
            self.commands.append((method, params))
            return {"accepted": True}

    async def run():
        gateway = Gateway()
        gateway.recorder = SessionRecorder(tmp_path)
        gateway.transport = Transport()
        gateway.operator = Client()
        gateway.armed = True
        gateway.safety.set_armed(True)
        gateway.control_epoch = 5

        class Recognizer:
            def recognize_wav(self, _payload):
                gateway.control_epoch += 1
                return {"text": "向前走", "elapsed_ms": 1}

        gateway.voice = Recognizer()
        result = await gateway.execute_voice(b"in-memory wav")
        assert result["status"] == "refused"
        assert "状态发生变化" in result["reason"]
        assert gateway.transport.commands == []

    asyncio.run(run())


def test_zero_velocity_heartbeats_do_not_invalidate_voice_but_real_motion_does():
    class Client:
        async def send_json(self, _message):
            pass

    class Transport:
        connected = True

        def __init__(self):
            self.commands = []

        async def notify(self, method, params=None):
            self.commands.append((method, params))

    async def run():
        gateway = Gateway()
        gateway.transport = Transport()
        gateway.target = {"target_type": "sim"}
        gateway.operator = Client()
        gateway.armed = True
        gateway.safety.set_armed(True)
        epoch = gateway.control_epoch

        for _ in range(50):
            await gateway.handle_ws_message(
                {"type": "move", "vx": 0, "vy": 0, "vyaw": 0}, gateway.operator,
            )
        assert gateway.control_epoch == epoch

        await gateway.handle_ws_message(
            {"type": "move", "vx": 0.1, "vy": 0, "vyaw": 0}, gateway.operator,
        )
        assert gateway.control_epoch == epoch + 1

    asyncio.run(run())


def test_voice_walk_is_a_short_safety_limited_pulse(tmp_path):
    class Client:
        async def send_json(self, _message):
            pass

    class Transport:
        connected = True

        def __init__(self):
            self.commands = []

        async def notify(self, method, params=None):
            self.commands.append((method, params))

        async def request(self, method, params=None):
            self.commands.append((method, params))
            return {"accepted": True}

    class Recognizer:
        def recognize_wav(self, _payload):
            return {"text": "向前走", "elapsed_ms": 1}

    async def run():
        gateway = Gateway()
        gateway.recorder = SessionRecorder(tmp_path)
        gateway.transport = Transport()
        gateway.operator = Client()
        gateway.armed = True
        gateway.safety.set_armed(True)
        gateway.voice = Recognizer()
        result = await gateway.execute_voice(b"in-memory wav")
        assert result["status"] == "started"
        task = gateway.voice_motion_task
        assert task is not None
        await task
        moves = [params for method, params in gateway.transport.commands if method == "robot.move"]
        assert moves[0] == {"vx": 0.20, "vy": 0.0, "vyaw": 0.0}
        assert moves[-1] == {"vx": 0, "vy": 0, "vyaw": 0}
        assert len(moves) >= 3

    asyncio.run(run())


def test_onboard_voice_events_are_relayed_to_station_clients(tmp_path):
    class Client:
        def __init__(self):
            self.messages = []

        async def send_json(self, message):
            self.messages.append(message)

    async def run():
        gateway = Gateway()
        gateway.recorder = SessionRecorder(tmp_path)
        first, second = Client(), Client()
        gateway.clients.update((first, second))
        await gateway.on_voice_event({
            "request_id": "board-1", "text": "向前走", "intent": "forward",
            "status": "accepted", "ts_ms": 500,
        })
        for client in (first, second):
            assert client.messages == [{
                "type": "voice_event", "source": "robot_voice", "request_id": "board-1",
                "text": "向前走", "intent": "forward", "status": "accepted", "reason": "", "ts_ms": 500,
            }]

    asyncio.run(run())
