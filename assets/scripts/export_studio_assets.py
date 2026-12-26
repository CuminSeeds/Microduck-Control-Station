"""Create the small robot-tree contract consumed by studio tooling.

The first studio build uses a procedural Three.js mesh, so this command intentionally
keeps the tree independent of an optional GLB export. It also records the visual mesh
names from the official MJCF for a later asset bake.
"""
from __future__ import annotations

import argparse
import json
import xml.etree.ElementTree as ET
from pathlib import Path

JOINT_NAMES = [
    "left_hip_yaw", "left_hip_roll", "left_hip_pitch", "left_knee", "left_ankle",
    "neck_pitch", "head_pitch", "head_yaw", "head_roll", "mouth",
    "right_hip_yaw", "right_hip_roll", "right_hip_pitch", "right_knee", "right_ankle",
]


def collect_visual_meshes(xml_path: Path) -> list[str]:
    root = ET.parse(xml_path).getroot()
    return sorted({mesh.attrib["mesh"] for mesh in root.iter("geom") if mesh.attrib.get("class") == "visual" and "mesh" in mesh.attrib})


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--scene", type=Path, default=Path("microduck_rl/src/mjlab_microduck/robot/microduck/robot_groundcontact_backlash.xml"))
    parser.add_argument("--output", type=Path, default=Path("assets/studio_3d/robot_tree.json"))
    args = parser.parse_args()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    tree = {
        "schema_version": 1,
        "asset": "microduck",
        "coordinate_system": "z_up",
        "joints": [{"index": i, "name": name, "parent": "trunk" if i not in (5, 6, 7, 8, 9) else "head"} for i, name in enumerate(JOINT_NAMES)],
        "bodies": [
            {"name": "trunk", "parent": None, "position": [0, 0, 0.12]},
            {"name": "head", "parent": "trunk", "position": [0.12, 0, 0.28]},
            {"name": "left_leg", "parent": "trunk", "position": [0, 0.105, 0]},
            {"name": "right_leg", "parent": "trunk", "position": [0, -0.105, 0]},
        ],
        "visual_meshes": collect_visual_meshes(args.scene) if args.scene.exists() else [],
    }
    args.output.write_text(json.dumps(tree, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {args.output}")


if __name__ == "__main__":
    main()
