from __future__ import annotations

import math
import sys
import threading
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

import mujoco
import numpy as np

from .constants import (
    DEFAULT_POSITION,
    HOME_TRUNK_Z,
    JOINT_NAMES,
    MOUTH_INDEX,
    POLICY_INDICES,
    SCENE_PATH,
    TIMESTEP,
    RL_SRC,
)


def gravity_in_trunk(quat: np.ndarray) -> np.ndarray:
    rotation = np.zeros(9, dtype=np.float64)
    mujoco.mju_quat2Mat(rotation, np.asarray(quat, dtype=np.float64))
    return -rotation.reshape(3, 3).T[:, 2]


def quaternion_to_yaw(quat: np.ndarray) -> float:
    w, x, y, z = [float(v) for v in quat]
    return math.atan2(2.0 * (w * z + x * y), 1.0 - 2.0 * (y * y + z * z))


@dataclass
class WorldSnapshot:
    t: float
    joints: np.ndarray
    velocities: np.ndarray
    currents_ma: np.ndarray
    quat: np.ndarray
    gyro: np.ndarray
    gravity: np.ndarray
    position: np.ndarray
    yaw: float
    targets: np.ndarray


class PhysicsWorld:
    """Single Microduck body backed by the official backlash MJCF scene.

    The world advances at 200 Hz. The controller calls ``control_tick`` every four
    physics steps, matching the 50 Hz policy loop used by the project.
    """

    def __init__(self, scene: Path | str = SCENE_PATH, *, no_bam: bool = False, seed: int = 7) -> None:
        if not Path(scene).exists():
            raise FileNotFoundError(f"MuJoCo scene not found: {scene}")
        self.no_bam = no_bam
        self._bam_config = None
        if no_bam:
            self.model = mujoco.MjModel.from_xml_path(str(scene))
        else:
            self.model = self._compile_bam_scene(Path(scene))
        self.model.opt.timestep = TIMESTEP
        self.data = mujoco.MjData(self.model)
        self.lock = threading.RLock()
        self.rng = np.random.default_rng(seed)
        self.bam_enabled = False
        self.bam_controller = None
        self.bam_motor_names: list[str] = []
        self.paused = False
        self.rtf = 0.0
        self.gain = 200.0
        self.hold_pose = True
        self.tick_count = 0
        self.control_count = 0
        self.last_control_time = 0.0
        self._joint_qpos: list[int] = []
        self._joint_qvel: list[int] = []
        self._actuator_ids: list[int] = []
        self._build_index()
        self._configure_bam()
        self.targets = np.asarray(DEFAULT_POSITION, dtype=np.float64)
        self._delayed_targets: deque[np.ndarray] = deque(maxlen=7)
        self._delay_steps = 0
        self.reset("STAND")

    def _configure_bam(self) -> None:
        if self.no_bam or self._bam_config is None:
            return
        try:
            from bam.mujoco import MujocoController
            carrier, actuator_names, motor_names = self._bam_config
            self.bam_controller = MujocoController(
                carrier,
                actuator_names,
                self.model,
                self.data,
                vin_drop_gain=0.1,
                vin_min=6.0,
            )
            self.bam_motor_names = motor_names
            self.bam_enabled = True
        except Exception as exc:
            raise RuntimeError("BAM initialization failed. Use --no-bam for XML actuators.") from exc

    def _compile_bam_scene(self, scene: Path):
        """Convert the official position actuators to the BAM M6 torque model.

        This mirrors ``scripts/infer_policy.py::load_mujoco_with_bam`` from the
        checked-in RL repository. If the optional BAM package is unavailable the
        caller gets the XML model and can still run with ``--no-bam``.
        """
        if not RL_SRC.exists():
            self.no_bam = True
            return mujoco.MjModel.from_xml_path(str(scene))
        try:
            sys.path.insert(0, str(RL_SRC))
            from bam.model import load_model
            from mjlab_microduck.bam_servos import resolve_joint_models, vectorize_parameters

            spec = mujoco.MjSpec.from_file(str(scene))
            targets = []
            for actuator in spec.actuators:
                target = actuator.target
                target_name = target.name if hasattr(target, "name") else str(target)
                if not target_name.startswith("passive_"):
                    targets.append((actuator, target_name))
            joint_names = [target_name for _, target_name in targets]
            bam_model = load_model(motor_name="xl330", model="m6")
            bam_model.actuator.kp = 200.0
            bam_model.actuator.vin = 7.4
            carrier, joint_models, motor_names = resolve_joint_models(
                joint_names,
                "xl330",
                "m6",
                [(r"(left|right)_hip_pitch|(left|right)_knee|neck_pitch", "xl330m288t-MG")],
                default_model=bam_model,
            )
            force_limit = max(7.4 * m.get_parameters()["kt"].value / m.get_parameters()["R"].value for m in joint_models)
            carrier.actuator.kp = 200.0
            carrier.actuator.vin = 7.4
            carrier.actuator.max_current = bam_model.actuator.max_current
            actuator_names = []
            for actuator, target_name in targets:
                actuator.set_to_motor()
                actuator.forcelimited = True
                actuator.forcerange = (-force_limit, force_limit)
                actuator.ctrllimited = False
                actuator.gear = [1.0, 0, 0, 0, 0, 0]
                actuator_names.append(actuator.name)
                for joint in spec.joints:
                    if joint.name == target_name:
                        joint.damping = np.zeros((3, 1))
                        joint.frictionloss = 0.0
                        joint.solref_friction = (-5.0e4, -2.0e2)
                        joint.solimp_friction = (0.99, 0.9999, 0.001, 0.5, 2.0)
                        break
            vectorize_parameters(carrier, joint_models)
            self._bam_config = (carrier, actuator_names, motor_names)
            return spec.compile()
        except Exception:
            self._bam_config = None
            self.no_bam = True
            return mujoco.MjModel.from_xml_path(str(scene))

    def _build_index(self) -> None:
        for name in JOINT_NAMES:
            joint_id = mujoco.mj_name2id(self.model, mujoco.mjtObj.mjOBJ_JOINT, name)
            if joint_id < 0:
                raise RuntimeError(f"scene has no joint {name}")
            actuator_id = mujoco.mj_name2id(self.model, mujoco.mjtObj.mjOBJ_ACTUATOR, name)
            if actuator_id < 0:
                raise RuntimeError(f"scene has no actuator {name}")
            self._joint_qpos.append(int(self.model.jnt_qposadr[joint_id]))
            self._joint_qvel.append(int(self.model.jnt_dofadr[joint_id]))
            self._actuator_ids.append(actuator_id)
        trunk_id = mujoco.mj_name2id(self.model, mujoco.mjtObj.mjOBJ_JOINT, "trunk_base_freejoint")
        if trunk_id < 0:
            raise RuntimeError("scene has no trunk_base_freejoint")
        self._trunk_qpos = int(self.model.jnt_qposadr[trunk_id])
        self._trunk_dof = int(self.model.jnt_dofadr[trunk_id])

    def _keyframe(self, name: str) -> int:
        wanted = name.upper()
        for index in range(self.model.nkey):
            key_name = mujoco.mj_id2name(self.model, mujoco.mjtObj.mjOBJ_KEY, index)
            if key_name and key_name.upper() == wanted:
                return index
        raise ValueError(f"unknown keyframe {name!r}")

    def reset(self, keyframe: str = "STAND") -> None:
        with self.lock:
            key = self._keyframe(keyframe)
            self.keyframe = keyframe.upper()
            self.data.qpos[:] = self.model.key_qpos[key]
            self.data.qvel[:] = 0.0
            self.data.act[:] = 0.0
            self.data.ctrl[:] = self.model.key_ctrl[key]
            self.targets[:] = self.data.qpos[self._joint_qpos]
            self._delayed_targets.clear()
            self._delay_steps = 0
            for _ in range(7):
                self._delayed_targets.append(self.targets.copy())
            mujoco.mj_forward(self.model, self.data)
            self._held_qpos = self.data.qpos.copy()
            if self.bam_controller is not None:
                self.bam_controller.reset(self.data.qpos)
            self.tick_count = 0
            self.control_count = 0

    def set_targets(self, targets: Iterable[float]) -> None:
        values = np.asarray(list(targets), dtype=np.float64)
        if values.shape != (len(JOINT_NAMES),):
            raise ValueError(f"expected {len(JOINT_NAMES)} joint targets")
        if not np.all(np.isfinite(values)):
            raise ValueError("joint targets must be finite")
        self.targets[:] = np.clip(values, -math.pi, math.pi)

    def foot_height(self, side: str) -> float | None:
        """Height over the z=0 floor, if the scene has the v11 foot sites."""
        with self.lock:
            site = mujoco.mj_name2id(self.model, mujoco.mjtObj.mjOBJ_SITE, f"{side}_foot")
            return float(self.data.site_xpos[site, 2]) if site >= 0 else None

    def _apply_targets_with_delay(self) -> None:
        self._delayed_targets.append(self.targets.copy())
        self._delay_steps = int(self.rng.integers(3, 7))
        delayed = list(self._delayed_targets)
        source = delayed[max(0, len(delayed) - 1 - self._delay_steps)]
        if self.bam_controller is not None:
            for name, target in zip(JOINT_NAMES, source):
                self.bam_controller.set_q_target(name, float(target))
            self.bam_controller.update()
        else:
            self.data.ctrl[self._actuator_ids] = source

    def step(self, ticks: int = 1) -> None:
        with self.lock:
            if self.paused:
                return
            for _ in range(max(1, int(ticks))):
                self._apply_targets_with_delay()
                mujoco.mj_step(self.model, self.data)
                if self.hold_pose:
                    self.data.qpos[:] = self._held_qpos
                    self.data.qvel[:] = 0.0
                    mujoco.mj_forward(self.model, self.data)
                self.tick_count += 1

    def snapshot(self) -> WorldSnapshot:
        with self.lock:
            qpos = np.asarray([self.data.qpos[i] for i in self._joint_qpos], dtype=np.float64)
            qvel = np.asarray([self.data.qvel[i] for i in self._joint_qvel], dtype=np.float64)
            force = np.asarray(self.data.actuator_force[self._actuator_ids], dtype=np.float64)
            quat = np.asarray(self.data.qpos[self._trunk_qpos + 3 : self._trunk_qpos + 7], dtype=np.float64)
            gyro = np.asarray(self.data.qvel[self._trunk_dof + 3 : self._trunk_dof + 6], dtype=np.float64)
            position = np.asarray(self.data.qpos[self._trunk_qpos : self._trunk_qpos + 3], dtype=np.float64)
            gravity = gravity_in_trunk(quat)
            return WorldSnapshot(
                t=float(self.data.time),
                joints=qpos,
                velocities=qvel,
                currents_ma=np.abs(force) * 100.0,
                quat=quat.copy(),
                gyro=gyro.copy(),
                gravity=gravity,
                position=position.copy(),
                yaw=quaternion_to_yaw(quat),
                targets=self.targets.copy(),
            )

    def push(self, vx: float, vy: float) -> None:
        if not math.isfinite(vx) or not math.isfinite(vy):
            raise ValueError("push velocity must be finite")
        with self.lock:
            self.data.qvel[self._trunk_dof : self._trunk_dof + 2] += [float(vx), float(vy)]

    def set_paused(self, paused: bool) -> None:
        self.paused = bool(paused)

    def set_hold_pose(self, hold: bool) -> None:
        with self.lock:
            if hold and not self.hold_pose:
                self._held_qpos = self.data.qpos.copy()
            self.hold_pose = bool(hold)

    def set_gain(self, kp: float) -> None:
        if not 0 <= kp <= 65535:
            raise ValueError("kp is outside the motor gain range")
        with self.lock:
            self.gain = kp
            if self.bam_controller is not None:
                self.bam_controller.model.actuator.kp = kp
            else:
                self.model.actuator_gainprm[self._actuator_ids, 0] = kp
                self.model.actuator_biasprm[self._actuator_ids, 1] = -kp

    def set_kinematic_pose(self, joints: Iterable[float], trunk_z: float | None = None) -> None:
        """Place the actuated joints on a guarded posture trajectory.

        Sit/stand is a deliberate posture transition. Holding the official
        MuJoCo keyframe during that short transition prevents a low-clearance
        seated body from receiving a transient BAM torque impulse and rolling
        onto its side.
        """
        values = np.asarray(list(joints), dtype=np.float64)
        if values.size != len(JOINT_NAMES):
            raise ValueError(f"expected {len(JOINT_NAMES)} joint values")
        with self.lock:
            for index, qpos_index in enumerate(self._joint_qpos):
                self.data.qpos[qpos_index] = values[index]
            if trunk_z is not None:
                self.data.qpos[self._trunk_qpos + 2] = float(trunk_z)
            self.data.qvel[:] = 0.0
            mujoco.mj_forward(self.model, self.data)
            self._held_qpos = self.data.qpos.copy()
