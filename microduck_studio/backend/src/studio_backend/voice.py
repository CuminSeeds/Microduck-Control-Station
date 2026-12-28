from __future__ import annotations

import array
import io
import json
import re
import threading
import time
import wave
from pathlib import Path
from typing import Any, Iterator


MAX_SECONDS = 8.0
SAMPLE_RATE = 16_000
MODEL_NAME = "sherpa-onnx-streaming-zipformer-small-ctc-zh-int8-2025-04-01"
SKILLS = frozenset({"ground_pick", "roulade", "kick_left", "kick_right"})
VOICE_DIR = Path(__file__).resolve().parents[4] / "assets" / "voice"


class VoiceUnavailable(RuntimeError):
    pass


def model_directory() -> Path:
    configured = __import__("os").environ.get("MCS_VOICE_MODEL_DIR")
    if configured:
        return Path(configured).expanduser().resolve()
    return Path(__file__).resolve().parents[4] / "assets" / "voice" / "models" / MODEL_NAME


def microphone_status() -> dict[str, Any]:
    directory = model_directory()
    missing = [name for name in ("model.int8.onnx", "tokens.txt") if not (directory / name).is_file()]
    try:
        import sherpa_onnx
        runtime = getattr(sherpa_onnx, "__version__", "installed")
    except ImportError:
        runtime = None
    return {
        "available": not missing and runtime is not None,
        "runtime": runtime,
        "model": MODEL_NAME,
        "missing": (["sherpa-onnx"] if runtime is None else []) + missing,
        "sample_rate": SAMPLE_RATE,
        "max_seconds": MAX_SECONDS,
    }


class OfflineRecognizer:
    """One in-memory, endpointed utterance. Audio is never written to disk."""

    def __init__(self, directory: Path | None = None) -> None:
        self.directory = directory or model_directory()
        self._lock = threading.Lock()
        self._recognizer = None

    def _load(self):
        if self._recognizer is not None:
            return self._recognizer
        model = self.directory / "model.int8.onnx"
        tokens = self.directory / "tokens.txt"
        if not model.is_file() or not tokens.is_file():
            raise VoiceUnavailable("本地语音模型尚未安装，请运行 python tools/setup_voice_model.py")
        try:
            import sherpa_onnx
        except ImportError as exc:
            raise VoiceUnavailable("缺少离线识别组件，请运行 start_microduck.ps1 安装依赖") from exc
        self._recognizer = sherpa_onnx.OnlineRecognizer.from_zipformer2_ctc(
            tokens=str(tokens),
            model=str(model),
            num_threads=2,
            sample_rate=SAMPLE_RATE,
            feature_dim=80,
            enable_endpoint_detection=True,
            rule1_min_trailing_silence=0.45,
            rule2_min_trailing_silence=0.2,
            rule3_min_utterance_length=12.0,
            decoding_method="greedy_search",
            provider="cpu",
        )
        return self._recognizer

    def recognize_wav(self, payload: bytes) -> dict[str, Any]:
        if not 44 <= len(payload) <= 44 + int(MAX_SECONDS * SAMPLE_RATE * 2) + 4096:
            raise ValueError("语音片段无效或超过 8 秒")
        try:
            with wave.open(io.BytesIO(payload), "rb") as wav:
                if wav.getcomptype() != "NONE" or wav.getsampwidth() != 2 or wav.getnchannels() != 1:
                    raise ValueError("语音输入必须是 16 位单声道 PCM")
                if wav.getframerate() != SAMPLE_RATE:
                    raise ValueError("语音输入采样率必须为 16000 Hz")
                count = wav.getnframes()
                if count < SAMPLE_RATE // 5 or count > int(MAX_SECONDS * SAMPLE_RATE):
                    raise ValueError("请说一句 0.2 到 8 秒的语音指令")
                raw = wav.readframes(count)
                if len(raw) != count * 2:
                    raise ValueError("语音片段数据不完整")
        except (wave.Error, EOFError) as exc:
            raise ValueError("无法读取麦克风音频") from exc

        samples = array.array("h")
        samples.frombytes(raw)
        if __import__("sys").byteorder != "little":
            samples.byteswap()
        started = time.perf_counter()
        with self._lock:
            recognizer = self._load()
            stream = recognizer.create_stream()
            # This streaming CTC model decodes whole chunks with right context.
            # Give it a short lead-in and flush the last partial chunk offline.
            # The padding is synthetic, outside the user's 8-second audio budget.
            audio = [0.0] * (SAMPLE_RATE * 80 // 1000)
            audio.extend(sample / 32768.0 for sample in samples)
            audio.extend([0.0] * SAMPLE_RATE)
            stream.accept_waveform(SAMPLE_RATE, audio)
            stream.input_finished()
            while recognizer.is_ready(stream):
                recognizer.decode_stream(stream)
            text = recognizer.get_result(stream)
        text = re.sub(r"\s+", "", text or "").strip("，。！？、,.!?；;:：")
        return {"text": text, "elapsed_ms": round((time.perf_counter() - started) * 1000)}


class VoiceCommands:
    # Keep command parsing deterministic and cheap enough to share with the
    # Radxa runtime. Speech recognition is a separate component.
    _polite_prefixes = (
        "小鸭小鸭", "小鸭子", "小鸭", "鸭鸭", "microduck",
        "我想看你", "给我", "表演一个", "表演个", "表演", "来一个", "来个", "做一个", "做个",
        "我想让你", "我想请你", "麻烦你帮我", "请你帮我", "可以帮我", "麻烦你",
        "请帮我", "请你", "帮我", "麻烦", "请", "我想", "现在", "能不能", "可不可以",
    )
    _polite_suffixes = (
        "可以吗", "行不行", "好吗", "行吗", "谢谢", "一下下", "一会儿", "一会",
        "一下", "一点", "吧", "呀", "啦", "嘛", "呗",
    )
    _negative = ("不", "别", "没", "勿", "禁止")
    _compound = ("然后", "接着", "再", "或者", "还是", "同时")
    _punctuation = re.compile(r"[\s，。！？、,.!?；;:：…·\"'“”‘’（）()【】\[\]{}]+")

    def __init__(self, path: Path | None = None) -> None:
        path = path or VOICE_DIR / "commands.zh-CN.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        self.phrases = {
            self._punctuation.sub("", phrase).lower(): intent
            for intent, phrases in data["commands"].items()
            for phrase in phrases
        }
        self.examples = data.get("skill_examples", {})
        groups = json.loads((VOICE_DIR / "syllables.zh-CN.json").read_text(encoding="utf-8"))
        self._sounds = {ch: sound for sound, chars in groups.items() for ch in chars}
        self._alternatives: dict[tuple[str, ...], list[tuple[str, str]]] = {}
        for phrase, skill in self.phrases.items():
            if skill not in SKILLS or skill not in self.examples:
                continue
            self._index(phrase, skill)
            # Only the primary skill name may be missing a final syllable.
            if len(phrase) >= 3 and phrase == data["commands"][skill][0]:
                self._index(phrase[:-1], skill)

    def _key(self, phrase: str) -> tuple[str, ...]:
        return tuple(self._sounds.get(ch, ch) for ch in phrase)

    def _index(self, phrase: str, skill: str) -> None:
        self._alternatives.setdefault(self._key(phrase), []).append((phrase, skill))

    def _forms(self, text: str) -> Iterator[str]:
        candidate = self._punctuation.sub("", text or "").lower()
        while candidate:
            yield candidate
            prefix = next((p for p in self._polite_prefixes if candidate.startswith(p)), None)
            if prefix:
                candidate = candidate[len(prefix):]
                continue
            suffix = next((s for s in self._polite_suffixes if candidate.endswith(s)), None)
            if not suffix:
                break
            candidate = candidate[:-len(suffix)]

    def suggest(self, text: str) -> str | None:
        """Suggest a single skill for review. Never turn phonetics into an action."""
        matches = set()
        for form in self._forms(text):
            if form in self.phrases:
                return None
            if len(form) < 2 or any(w in form for w in self._negative + self._compound):
                continue
            for phrase, skill in self._alternatives.get(self._key(form), ()):
                # Require some literal evidence too, e.g. 做题 isn't 左踢.
                if any(a == b for a, b in zip(phrase, form)):
                    matches.add(skill)
        return matches.pop() if len(matches) == 1 else None

    def explain_miss(self, text: str) -> str:
        forms = list(self._forms(text))
        core = forms[-1] if forms else ""
        if any(w in core for w in self._negative):
            return "听到了否定词，没有执行动作"
        if any(w in core for w in self._compound):
            return "一次只说一个动作吧"
        if len(core) == 1:
            return f"只听清“{core}”，未执行。请重说完整指令"
        if core.endswith("取"):
            return "想让小鸭低头啄取的话，可以说「捡起来」"
        if "踢" in core or (len(core) > 1 and "<unk>" in core and self._key(core)[0] in ("zuo", "you")):
            return "有几个音没听清，试试说「左脚踢一下」或「右脚踢一下」"
        if "<unk>" in text:
            return "有几个音没听清，请再说一次"
        return "没听懂要做哪个动作。可以说「翻个跟头」或「捡起来」"

    def parse(self, text: str, state: dict[str, Any] | None) -> dict[str, Any] | None:
        # Only a whole, explicitly supported command can execute automatically.
        intent = next((self.phrases[f] for f in self._forms(text) if f in self.phrases), None)
        if intent == "stop":
            return {"name": intent, "type": "rpc", "method": "robot.stop", "params": {}}
        if not intent:
            return None
        if intent in {"stand", "sit"}:
            seated = bool((state or {}).get("seated"))
            needs_toggle = (intent == "stand" and seated) or (intent == "sit" and not seated)
            if not needs_toggle:
                return {"name": intent, "type": "noop", "params": {}}
            return {"name": intent, "type": "rpc", "method": "robot.do", "params": {"skill": "sit_toggle"}}
        if intent == "chirp":
            return {"name": intent, "type": "rpc", "method": "robot.sound", "params": {"tag": "chirp"}}
        if intent in SKILLS:
            return {"name": intent, "type": "rpc", "method": "robot.do", "params": {"skill": intent}}
        emotions = {
            "emotion_yes": "yes", "emotion_no": "no", "emotion_curious": "curious",
            "emotion_mmh": "mmh", "emotion_laugh": "laugh", "emotion_excited": "excited",
            "emotion_mock": "mock", "emotion_angry": "angry", "emotion_sad": "sad",
        }
        if intent in emotions:
            return {"name": intent, "type": "rpc", "method": "robot.do", "params": {"skill": emotions[intent]}}
        motion = {
            "forward": (0.20, 0.0, 0.0),
            "backward": (-0.20, 0.0, 0.0),
            "turn_left": (0.0, 0.0, 0.50),
            "turn_right": (0.0, 0.0, -0.50),
        }
        if intent in motion:
            vx, vy, vyaw = motion[intent]
            return {"name": intent, "type": "move", "params": {"vx": vx, "vy": vy, "vyaw": vyaw}, "duration_ms": 700}
        return None
