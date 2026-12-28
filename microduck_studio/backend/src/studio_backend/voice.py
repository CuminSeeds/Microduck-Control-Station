from __future__ import annotations

import array
import io
import re
import threading
import time
import wave
from pathlib import Path
from typing import Any


MAX_SECONDS = 8.0
SAMPLE_RATE = 16_000
MODEL_NAME = "sherpa-onnx-streaming-zipformer-small-ctc-zh-int8-2025-04-01"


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
            stream.accept_waveform(SAMPLE_RATE, [sample / 32768.0 for sample in samples])
            stream.input_finished()
            while recognizer.is_ready(stream):
                recognizer.decode_stream(stream)
            text = recognizer.get_result(stream)
        text = re.sub(r"\s+", "", text or "").strip("，。！？、,.!?；;:：")
        return {"text": text, "elapsed_ms": round((time.perf_counter() - started) * 1000)}


class VoiceCommands:
    # Keep command parsing deterministic and cheap enough to share with the
    # Radxa runtime. Speech recognition is a separate component.
    _wake_prefixes = ("小鸭小鸭", "小鸭子", "小鸭", "鸭鸭", "microduck")
    _polite_prefixes = (
        "我想让你", "我想请你", "麻烦你帮我", "请你帮我", "可以帮我", "麻烦你",
        "请帮我", "请你", "帮我", "麻烦", "请", "我想", "现在", "能不能", "可不可以",
    )
    _polite_suffixes = (
        "可以吗", "行不行", "好吗", "行吗", "谢谢", "一下下", "一会儿", "一会",
        "一下", "一点", "吧", "呀", "啦",
    )
    _negations = ("不要", "别再", "别", "不许", "不准", "不用", "无需", "不能", "不想")

    def __init__(self, path: Path | None = None) -> None:
        if path is None:
            path = Path(__file__).resolve().parents[4] / "assets" / "voice" / "commands.zh-CN.json"
        import json
        data = json.loads(path.read_text(encoding="utf-8"))
        self.phrases = {
            re.sub(r"[\s，。！？、,.!?；;:：]+", "", phrase): intent
            for intent, phrases in data["commands"].items()
            for phrase in phrases
        }

    def parse(self, text: str, state: dict[str, Any] | None) -> dict[str, Any] | None:
        normalized = re.sub(
            r"[\s，。！？、,.!?；;:：…·\"'“”‘’（）()【】\[\]{}]+", "", text or "",
        ).strip().lower()
        for prefix in self._wake_prefixes:
            if normalized.startswith(prefix):
                normalized = normalized[len(prefix):]
                break

        # Exact aliases always win, including explicit commands such as “别动”.
        intent = self.phrases.get(normalized)
        if not intent:
            # Trim only known conversational wrappers. Unknown extra words and
            # compound commands remain unmatched so they cannot trigger a
            # partial, surprising action.
            candidate = normalized
            while candidate:
                intent = self.phrases.get(candidate)
                if intent:
                    break
                for prefix in self._polite_prefixes:
                    if candidate.startswith(prefix):
                        candidate = candidate[len(prefix):]
                        break
                else:
                    for suffix in self._polite_suffixes:
                        if candidate.endswith(suffix):
                            candidate = candidate[:-len(suffix)]
                            break
                    else:
                        break
            if not intent and any(word in candidate for word in self._negations):
                return None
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
        if intent in {"ground_pick", "roulade", "kick_left", "kick_right"}:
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
