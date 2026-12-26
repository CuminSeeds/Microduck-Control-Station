from __future__ import annotations

import numpy as np

from .constants import DEFAULT_POSITION, POLICY_INDICES


class ObservationBuilder:
    """Build the 61-element observation used by the v11 legacy policies."""

    size = 61

    def __init__(self) -> None:
        self.last_action = np.zeros(14, dtype=np.float32)

    def reset(self) -> None:
        self.last_action.fill(0)

    def build(
        self,
        gyro: np.ndarray,
        gravity: np.ndarray,
        joints: np.ndarray,
        velocities: np.ndarray,
        command: np.ndarray,
        head: np.ndarray,
        body_pose: np.ndarray,
    ) -> np.ndarray:
        joints14 = np.asarray(joints, dtype=np.float32)[list(POLICY_INDICES)]
        vel14 = np.asarray(velocities, dtype=np.float32)[list(POLICY_INDICES)]
        delta = joints14 - np.asarray(DEFAULT_POSITION, dtype=np.float32)[list(POLICY_INDICES)]
        cmd = np.zeros(13, dtype=np.float32)
        cmd[:3] = np.asarray(command, dtype=np.float32)[:3]
        cmd[3:7] = np.asarray(head, dtype=np.float32)[:4]
        # v11 uses z, roll, pitch in the body command block.
        cmd[9] = float(body_pose[0])
        cmd[10] = float(body_pose[1])
        cmd[11] = float(body_pose[2])
        result = np.concatenate(
            [
                np.asarray(gyro, dtype=np.float32)[:3],
                np.asarray(gravity, dtype=np.float32)[:3],
                delta,
                vel14,
                self.last_action,
                cmd,
            ]
        ).astype(np.float32)
        if result.size != self.size:
            raise RuntimeError(f"observation layout produced {result.size} values")
        return result

    def remember(self, action: np.ndarray) -> None:
        self.last_action[:] = np.asarray(action, dtype=np.float32)[:14]
