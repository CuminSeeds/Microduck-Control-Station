from __future__ import annotations

import argparse
import hashlib
import os
from pathlib import Path
import shutil
import sys
import tarfile
import tempfile
import urllib.request


NAME = "sherpa-onnx-streaming-zipformer-small-ctc-zh-int8-2025-04-01"
URL = f"https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/{NAME}.tar.bz2"
SHA256 = "b3b309f7ce4a737195fcc6963ea19b0653a7d3401580af5ae0d3e284cbb71f0b"
FILES = {
    f"{NAME}/model.int8.onnx": "model.int8.onnx",
    f"{NAME}/tokens.txt": "tokens.txt",
}
ROOT = Path(__file__).resolve().parents[1]


def install(destination: Path) -> Path:
    destination = destination.expanduser().resolve()
    if all((destination / name).is_file() for name in FILES.values()):
        return destination
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="mcs-asr-") as temporary:
        archive = Path(temporary) / f"{NAME}.tar.bz2"
        request = urllib.request.Request(URL, headers={"User-Agent": "Microduck-Control-Station"})
        print("Downloading the 21 MB sherpa-onnx Chinese ASR model…", flush=True)
        with urllib.request.urlopen(request, timeout=30) as response, archive.open("wb") as output:
            shutil.copyfileobj(response, output, length=1024 * 1024)
        digest = hashlib.sha256(archive.read_bytes()).hexdigest()
        if digest != SHA256:
            raise RuntimeError(f"模型校验失败，SHA-256={digest}")
        staging = destination.with_name(destination.name + ".installing")
        if staging.exists():
            shutil.rmtree(staging)
        staging.mkdir(parents=True)
        try:
            with tarfile.open(archive, "r:bz2") as bundle:
                for member_name, output_name in FILES.items():
                    member = bundle.getmember(f"./{member_name}")
                    if not member.isfile():
                        raise RuntimeError(f"无效模型文件 {member.name}")
                    source = bundle.extractfile(member)
                    if source is None:
                        raise RuntimeError(f"无法读取模型文件 {member.name}")
                    with source, (staging / output_name).open("wb") as output:
                        shutil.copyfileobj(source, output)
            destination.mkdir(parents=True, exist_ok=True)
            for name in FILES.values():
                os.replace(staging / name, destination / name)
        finally:
            shutil.rmtree(staging, ignore_errors=True)
    return destination


def main() -> int:
    parser = argparse.ArgumentParser(description="Install the local Chinese MCS voice model")
    parser.add_argument(
        "--destination",
        type=Path,
        default=ROOT / "assets" / "voice" / "models" / NAME,
    )
    args = parser.parse_args()
    try:
        path = install(args.destination)
    except Exception as exc:
        print(f"语音模型安装失败：{exc}", file=sys.stderr)
        return 1
    print(f"本地语音模型已就绪：{path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
