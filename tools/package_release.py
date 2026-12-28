"""Collect the files needed for a standalone MCS checkout from a development tree."""
from __future__ import annotations

import shutil
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile


ROOT = Path(__file__).resolve().parents[1]
DEST = ROOT / "release" / "Microduck-Control-Station"
FRONTEND = "microduck_studio/frontend"
RL = "microduck_rl/src/mjlab_microduck"
ROBOT = f"{RL}/robot/microduck"
PATTERNS = [
    ".gitignore", ".gitattributes", "README.md", "THIRD_PARTY.md", "requirements.txt", "pytest.ini",
    "start_microduck.cmd", "stop_microduck.cmd", "start_microduck.ps1", "stop_microduck.ps1",
    "tools/package_release.py", "tools/verify_offline_stack.py",
    "tools/setup_voice_model.py", "tools/build_voice_syllables.py",
    "assets/voice/syllables.zh-CN.json", "assets/voice/PYPINYIN-LICENSE.txt",
    "assets/voice/README.md", "assets/voice/commands.zh-CN.json", "assets/voice/board-protocol.md",
    "assets/scripts/*.py", "assets/studio_3d/robot_tree.json",
    "assets/policies/v11/*.onnx", "assets/policies/v11/manifest.json",
    "assets/vendor/bam/LICENSE", "assets/vendor/bam/README.md", "assets/vendor/bam/pyproject.toml",
    "assets/vendor/bam/bam/**/*.py", "assets/vendor/bam/bam/params/**/*.json",
    "microduck/LICENSE", "microduck/robotd/emotions/*.json", "microduck/robotd/emotions/*.wav",
    "microduck_rl/LICENSE", "microduck_rl/LICENSE-MODELS.md",
    f"{RL}/__init__.py", f"{RL}/bam_servos.py", f"{ROBOT}/scene_backlash.xml",
    f"{ROBOT}/robot_groundcontact_backlash.xml", f"{ROBOT}/assets/*.stl",
    "microduck_studio/README.md",
    *[f"{base}/{pattern}" for base in ("microduck_sim", "microduck_studio/backend")
      for pattern in ("pyproject.toml", "README.md", "src/**/*.py", "tests/**/*.py")],
    *[f"{FRONTEND}/{pattern}" for pattern in (
        "package.json", "package-lock.json", "tsconfig.json", "vite.config.ts", "index.html",
        "src/**/*.ts", "src/**/*.tsx", "src/**/*.css", "public/assets/brand/LICENSE.txt",
        "public/assets/brand/microduck.webp", "public/assets/sounds/chirp.wav",
        "public/assets/studio_3d/microduck_visual.glb",
    )],
]


def main() -> None:
    files: set[Path] = set()
    for pattern in PATTERNS:
        paths = [path for path in ROOT.glob(pattern) if path.is_file()]
        if not paths:
            raise FileNotFoundError(pattern)
        files.update(paths)
    DEST.mkdir(parents=True, exist_ok=True)
    archive = DEST.with_suffix(".zip")
    with ZipFile(archive, "w", compression=ZIP_DEFLATED, compresslevel=5) as bundle:
        for path in sorted(files):
            relative = path.relative_to(ROOT)
            target = DEST / relative
            if not target.resolve().is_relative_to(DEST.resolve()) or not path.resolve().is_relative_to(ROOT):
                raise ValueError(relative)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, target)
            bundle.write(path, Path(DEST.name) / relative)
    print(f"{len(files)} files in {archive} ({archive.stat().st_size / 2**20:.1f} MiB)")


if __name__ == "__main__":
    main()
