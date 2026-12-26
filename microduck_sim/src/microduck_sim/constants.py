from __future__ import annotations

import math
from pathlib import Path

API_VERSION = 79
PROTOCOL_VERSION = 1
TIMESTEP = 0.005
CONTROL_HZ = 50
PHYSICS_HZ = 200
DECIMATION = PHYSICS_HZ // CONTROL_HZ
HOME_TRUNK_Z = 0.12

JOINT_NAMES = (
    "left_hip_yaw",
    "left_hip_roll",
    "left_hip_pitch",
    "left_knee",
    "left_ankle",
    "neck_pitch",
    "head_pitch",
    "head_yaw",
    "head_roll",
    "mouth",
    "right_hip_yaw",
    "right_hip_roll",
    "right_hip_pitch",
    "right_knee",
    "right_ankle",
)

DEFAULT_POSITION = (
    0.0,
    -0.0872664626,
    -0.457924,
    -0.00494,
    0.452984,
    0.3490658504,
    0.3490658504,
    0.0,
    0.0,
    0.0,
    0.0,
    0.0872664626,
    0.457924,
    0.00494,
    -0.452984,
)

# Official STAND/SIT keyframe joint targets from scene_backlash.xml. Keeping
# these values in the controller gives the UI a gentle, collision-aware posture
# transition instead of stepping the learned policy's posture bit.
SIT_POSITION = (
    0.0,
    0.0,
    -0.5236,
    1.0472,
    0.0,
    0.5,
    1.6,
    0.0,
    0.0,
    0.0,
    0.0,
    0.0,
    0.5236,
    -1.0472,
    0.0,
)

MOUTH_CLOSED = -0.0872664626
MOUTH_OPEN = math.radians(30)
MOUTH_INDEX = JOINT_NAMES.index("mouth")
POLICY_INDICES = tuple(i for i in range(len(JOINT_NAMES)) if i != MOUTH_INDEX)
POLICY_NAMES = tuple(JOINT_NAMES[i] for i in POLICY_INDICES)

REPO_ROOT = Path(__file__).resolve().parents[3]
SCENE_PATH = REPO_ROOT / "microduck_rl" / "src" / "mjlab_microduck" / "robot" / "microduck" / "scene_backlash.xml"
POLICY_DIR = REPO_ROOT / "assets" / "policies" / "v11"
RL_SRC = REPO_ROOT / "microduck_rl" / "src"
