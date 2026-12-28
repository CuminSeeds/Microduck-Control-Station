# Third-party assets and code

Microduck Control Station is an independent project. This repository includes selected files from the following projects. Upstream licenses apply to their respective files.

- [Pollen Robotics Microduck](https://github.com/pollen-robotics/microduck/tree/73e7e31dc125d616ba00f10799683a1272535f7b) provides the robotd emotion timelines and sounds. The local chirp was rendered from the upstream sound generator and padded with 160 ms of silence. See [Apache-2.0](microduck/LICENSE) and the [license accompanying the brand image](microduck_studio/frontend/public/assets/brand/LICENSE.txt).
- [Pollen Robotics microduck_rl](https://github.com/pollen-robotics/microduck_rl/tree/5cb94acc14fdaeca0e0e2b20e076b18761db0aaf) provides the MuJoCo XML and servo helpers under [Apache-2.0](microduck_rl/LICENSE).
- **3D models © Pollen Robotics.** The STL meshes from microduck_rl and the derived [browser GLB](microduck_studio/frontend/public/assets/studio_3d/microduck_visual.glb) are distributed under [CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/). The [exporter](assets/scripts/export_microduck_visual_glb.py) assembles the meshes into a joint hierarchy, applies the model transforms and materials and writes a GLB. See the [original model notice](microduck_rl/LICENSE-MODELS.md). The noncommercial and share-alike terms also apply to this conversion.
- [Pollen Robotics microduck-policies v11](https://huggingface.co/pollen-robotics/microduck-policies/tree/v11) provides the original ONNX policies and manifest in assets/policies/v11. The upstream model card specifies [Apache-2.0](microduck/LICENSE).
- [Rhoban BAM](https://github.com/Rhoban/bam/tree/7aa9bb8c2d6d926fb60972e3de121893a3d7d6ec) provides actuator models and parameters. See [Apache-2.0](assets/vendor/bam/LICENSE).
- The optional offline Chinese voice feature installs the `sherpa-onnx` Python runtime from PyPI and downloads model weights from the upstream sherpa-onnx release. The weights are not redistributed in this repository. See the upstream terms and [voice model notes](assets/voice/README.md).

- [pypinyin 0.55.0](https://github.com/mozillazg/python-pinyin) generated the compact Mandarin syllable index for skill suggestions. See its [MIT license](assets/voice/PYPINYIN-LICENSE.txt). The generator is optional and the runtime only reads the JSON index.

The Python and npm packages installed at setup time retain their own licenses.
