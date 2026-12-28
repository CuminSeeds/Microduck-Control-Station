from __future__ import annotations

import json
import math
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


class SessionRecorder:
    def __init__(self, directory: Path | str = "recordings"):
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.path: Path | None = None
        self._file = None

    @property
    def recording(self) -> bool:
        return self._file is not None

    def start(self) -> Path:
        if self._file is not None and self.path is not None:
            return self.path
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
        suffix = 0
        while True:
            name = f"session-{stamp}.jsonl" if suffix == 0 else f"session-{stamp}-{suffix}.jsonl"
            path = self.directory / name
            try:
                recording = path.open("x", encoding="utf-8")
            except FileExistsError:
                suffix += 1
                continue
            self.path = path
            self._file = recording
            return path

    def append(self, kind: str, data: Any) -> None:
        if self._file is None:
            return
        self._file.write(json.dumps({"kind": kind, "data": data}, ensure_ascii=False) + "\n")
        self._file.flush()

    def list_recordings(self) -> list[dict[str, Any]]:
        """Return the small metadata list used by the replay picker."""
        result: list[dict[str, Any]] = []
        for path in sorted(self.directory.glob("*.jsonl"), reverse=True):
            result.append({
                "name": path.name,
                "size": path.stat().st_size,
                "modified": path.stat().st_mtime,
            })
        return result

    def load_states(self, name: str) -> list[tuple[float, dict[str, Any]]]:
        """Load state frames from a recording, rejecting paths outside the folder."""
        safe_name = Path(name).name
        if safe_name != name or not safe_name.endswith(".jsonl"):
            raise ValueError("invalid recording name")
        path = self.directory / safe_name
        if not path.exists():
            raise FileNotFoundError(safe_name)
        frames: list[tuple[float, dict[str, Any]]] = []
        with path.open("r", encoding="utf-8") as stream:
            for line in stream:
                try:
                    item = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if not isinstance(item, dict) or item.get("kind") != "state" or not isinstance(item.get("data"), dict):
                    continue
                state = item["data"]
                fallback = frames[-1][0] + 0.02 if frames else 0.0
                try:
                    timestamp = float(state.get("t", fallback))
                except (ValueError, TypeError):
                    timestamp = fallback
                if not math.isfinite(timestamp):
                    timestamp = fallback
                state["t"] = timestamp
                frames.append((timestamp, state))
        if not frames:
            raise ValueError("recording contains no state frames")
        return frames

    def stop(self) -> None:
        if self._file is not None:
            self._file.close()
        self._file = None
