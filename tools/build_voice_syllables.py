"""Generate the small offline skill index. Build only: pip install pypinyin==0.55.0"""
import json
from collections import defaultdict
from pathlib import Path

from pypinyin import lazy_pinyin


VOICE = Path(__file__).resolve().parents[1] / "assets" / "voice"


def main() -> None:
    data = json.loads((VOICE / "commands.zh-CN.json").read_text(encoding="utf-8"))
    chars = {ch for skill in data["skill_examples"] for phrase in data["commands"][skill] for ch in phrase}
    # Use one reading per character on both sides. Tone and polyphony make
    # this unsuitable for automatic dispatch, so the UI always asks first.
    sounds = {lazy_pinyin(ch)[0] for ch in chars}
    common = bytes(b for row in range(0xB0, 0xF8) for col in range(0xA1, 0xFF)
                   for b in (row, col)).decode("gb2312", errors="ignore")
    groups = defaultdict(str)
    for ch in sorted(chars.union(common)):
        sound = lazy_pinyin(ch)[0]
        if sound in sounds:
            groups[sound] += ch
    path = VOICE / "syllables.zh-CN.json"
    path.write_text(json.dumps(groups, sort_keys=True, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
