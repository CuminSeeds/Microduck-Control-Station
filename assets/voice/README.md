# Offline Chinese voice model

The model weights are installed locally by `python tools/setup_voice_model.py`. They are not
checked into this repository. That script downloads the published INT8 streaming CTC model directly
from the sherpa-onnx GitHub release, verifies its SHA-256 digest, and extracts only its model and
token files. It discards the release's sample recordings.

Model: `sherpa-onnx-streaming-zipformer-small-ctc-zh-int8-2025-04-01`

- Project and usage instructions: https://k2-fsa.github.io/sherpa/onnx/pretrained_models/small-online-models.html
- Release: https://github.com/k2-fsa/sherpa-onnx/releases/tag/asr-models
- Speech model weights remain subject to the terms specified by their upstream publisher.

This is an initial host-side candidate. Its Chinese accuracy must be measured against the supported
Microduck command set before production use. Board-side latency and resource use require a real
Radxa board measurement.

## Skill suggestions

`commands.zh-CN.json` contains explicit phrases and the longer examples offered for each
reviewable skill. The first phrase is the primary name. Only these names may be shortened
by one final syllable for a suggestion. Suggestions require operator confirmation.

The gateway reads `syllables.zh-CN.json` at startup. To regenerate it after changing skills,
install `pypinyin==0.55.0` in a development environment and run `python tools/build_voice_syllables.py`.
The generated file includes common characters with the same primary Mandarin pronunciation
as a character in the skill phrases. The matcher uses only the Python standard library at runtime.
