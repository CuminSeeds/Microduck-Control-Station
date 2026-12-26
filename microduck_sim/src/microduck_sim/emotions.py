"""Play the shipped robotd emotion timelines on the simulator's policy clock."""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .constants import REPO_ROOT

EMOTION_DIR = REPO_ROOT / "microduck" / "robotd" / "emotions"
MOUTH_LEAD_S = 0.1  # robotd/src/emotion.rs compensates for servo travel
FIELDS = ("neck", "head_pitch", "head_yaw", "head_roll", "body_z", "body_pitch", "mouth")


@dataclass(frozen=True)
class Emotion:
    times: np.ndarray
    values: np.ndarray
    sit_at: float | None

    @classmethod
    def load(cls, path: Path) -> Emotion:
        keys = json.loads(path.read_text(encoding="utf-8"))["keyframes"]
        times = np.array([key["t"] for key in keys], dtype=float)
        values = np.array([[key.get(field, 0) for field in FIELDS] for key in keys], dtype=float)
        if (not keys or times.ndim != 1 or not np.isfinite(times).all() or
                not np.isfinite(values).all() or np.any(np.diff(times) <= 0)):
            raise ValueError("invalid keyframes")
        sit_at = next((float(t) for t, key in zip(times, keys) if key.get("skill") == "sit"), None)
        return cls(times, values, sit_at)

    def frame(self, seconds: float) -> tuple[np.ndarray, np.ndarray, float]:
        # Interpolate joint commands, never the base transform or the measured joints.
        values = [np.interp(seconds, self.times, channel) for channel in self.values[:, :-1].T]
        mouth = np.interp(seconds + MOUTH_LEAD_S, self.times, self.values[:, -1])
        return np.array(values[:4]), np.array([values[4], 0, values[5]]), float(np.clip(mouth, 0, 1))


def load_emotions() -> dict[str, Emotion]:
    emotions = {}
    for path in sorted(EMOTION_DIR.glob("*.json")):
        try:
            emotions[path.stem] = Emotion.load(path)
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
            logging.warning("Skipping %s: %s", path, exc)
    return emotions
