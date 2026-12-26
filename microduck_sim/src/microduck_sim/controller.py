from __future__ import annotations

import logging
import math
from pathlib import Path
from typing import Any

import numpy as np

from .constants import CONTROL_HZ, DEFAULT_POSITION, JOINT_NAMES, MOUTH_CLOSED, MOUTH_INDEX, MOUTH_OPEN, POLICY_DIR, POLICY_INDICES, SIT_POSITION
from .obs import ObservationBuilder
from .emotions import load_emotions
from .physics import PhysicsWorld, WorldSnapshot

KICKS = {"kick_left", "kick_right"}
EPISODES = KICKS | {"ground_pick", "roulade"}
SKILL_TICKS = {name: round(seconds * CONTROL_HZ) for name, seconds in {
    "sit_toggle": 2.0, "ground_pick": 2.8, "kick_left": 0.5, "kick_right": 0.5, "roulade": 1.0,
}.items()}
SETTLE_TICKS = round(0.4 * CONTROL_HZ)
RECOVER_TICKS = round(0.2 * CONTROL_HZ)
RECOVERY = {**dict.fromkeys(KICKS, RECOVER_TICKS), "ground_pick": RECOVER_TICKS, "roulade": round(0.7 * CONTROL_HZ)}
KICK_REFERENCE_TICKS = round(0.12 * CONTROL_HZ)
HIP_ROLL = (JOINT_NAMES.index("left_hip_roll"), JOINT_NAMES.index("right_hip_roll"))
HEAD_PITCH = JOINT_NAMES.index("head_pitch")
CHIRP_SECONDS = 0.45  # microduck/autod/src/brain.rs, QUACK_ANIM_S


class PolicyController:
    """Policy runner with an ONNX path and a deterministic fallback.

    The fallback is intentionally conservative. It keeps the official pose and adds
    a small alternating leg swing for visibility when onnxruntime is unavailable.
    """

    def __init__(self, world: PhysicsWorld, policy_dir: Path = POLICY_DIR, *, use_onnx: bool = True) -> None:
        self.world = world
        self.policy_dir = Path(policy_dir)
        self.use_onnx = use_onnx
        self.session: Any = None
        self.sessions: dict[str, Any] = {}
        self.policy_name = "velstand"
        self.command = np.zeros(3, dtype=np.float32)
        self.head = np.zeros(4, dtype=np.float32)
        self.body_pose = np.zeros(3, dtype=np.float32)
        self.mouth_open = 0.0
        self.chirp_start: int | None = None
        self.enabled = False
        self.armed = False
        self.last_action = np.zeros(14, dtype=np.float32)
        self.obs = ObservationBuilder()
        self.emotions = load_emotions()
        self.skill_ticks = {**SKILL_TICKS, **{
            name: math.floor(float(emotion.times[-1]) * CONTROL_HZ) + 1
            for name, emotion in self.emotions.items()
        }}
        self.skill_name = ""
        self.skill_phase = ""
        self.skill_start = 0
        self.ready_tick = SETTLE_TICKS
        self.kick_offset = np.zeros(len(JOINT_NAMES))
        self.kick_peak: float | None = None
        self.last_kick: dict[str, Any] | None = None
        self.sit_requested = False
        self.sit_flag = 0.0
        self.sit_target = 0.0
        self.sit_start = 0
        self._load_policy()

    def _load_policy(self) -> None:
        if not self.use_onnx:
            return
        try:
            import onnxruntime as ort
            files = {
                "velstand": "velstand.onnx",
                "sitstand": "alpha_sitstand.onnx",
                "ground_pick": "alpha_ground_pick.onnx",
                "kick_left": "ball_kick_left.onnx",
                "kick_right": "ball_kick_right.onnx",
                "roulade": "roulade.onnx",
            }
            for name, filename in files.items():
                path = self.policy_dir / filename
                if not path.exists():
                    continue
                try:
                    session = ort.InferenceSession(str(path), providers=["CPUExecutionProvider"])
                    inputs = session.get_inputs()
                    outputs = session.get_outputs()
                    if (len(inputs) != 1 or len(inputs[0].shape) != 2 or inputs[0].shape[-1] != 61
                            or outputs[0].shape[-1] != 14):
                        raise ValueError("expected v11 observation/action dimensions 61/14")
                    self.sessions[name] = session
                except Exception as exc:
                    logging.warning("Skipping %s: %s", filename, exc)
            self.session = self.sessions.get("velstand")
        except Exception:
            self.session = None
            self.sessions = {}

    @property
    def policy_loaded(self) -> bool:
        return self.session is not None

    def reset(self, *, seated: bool = False) -> None:
        self.world.set_hold_pose(True)
        self.command.fill(0)
        self.head.fill(0)
        self.body_pose.fill(0)
        self.mouth_open = 0.0
        self.chirp_start = None
        self.last_action.fill(0)
        self.obs.reset()
        self.skill_name = ""
        self.skill_phase = ""
        self.last_kick = None
        self.ready_tick = self.world.control_count + SETTLE_TICKS
        self.sit_requested = seated
        self.sit_flag = self.sit_target = float(seated)
        self.policy_name = "sitstand" if seated else "velstand"

    def stop(self) -> None:
        self.command.fill(0)
        self.mouth_open = 0.0
        self.chirp_start = None
        self.last_kick = None
        if self.skill_name in EPISODES or self.skill_name in self.emotions:
            self.skill_name = self.skill_phase = ""
            self.policy_name = "sitstand" if self.sit_requested else "velstand"
            self.ready_tick = self.world.control_count + SETTLE_TICKS

    def set_move(self, vx: float, vy: float, vyaw: float) -> None:
        if not np.isfinite([vx, vy, vyaw]).all():
            raise ValueError("move must be finite")
        self.command[:] = np.clip([vx, vy, vyaw], [-0.4, -0.3, -1.2], [0.4, 0.3, 1.2])

    def set_head(self, neck_pitch: float, head_pitch: float, head_yaw: float, head_roll: float) -> None:
        if not np.isfinite([neck_pitch, head_pitch, head_yaw, head_roll]).all():
            raise ValueError("head angles must be finite")
        self.head[:] = np.clip([neck_pitch, head_pitch, head_yaw, head_roll], [-1.4, -1.4, -1.4, -0.5], [1.4, 1.4, 1.4, 0.5])

    def set_body_pose(self, z: float, roll: float, pitch: float, active: bool = True) -> None:
        if not np.isfinite([z, roll, pitch]).all():
            raise ValueError("pose must be finite")
        self.body_pose[:] = [z, roll, pitch] if active else 0.0

    def set_mouth(self, opening: float) -> None:
        if not math.isfinite(opening):
            raise ValueError("mouth opening must be finite")
        self.mouth_open = float(np.clip(opening, 0.0, 1.0))

    def trigger_chirp(self) -> None:
        # A sound while paused or resting must not queue motion for later.
        if self.enabled and not self.world.paused:
            self.chirp_start = self.world.control_count

    def _chirp_opening(self, tick: int) -> float:
        if self.chirp_start is None:
            return 0.0
        phase = (tick - self.chirp_start + 1) / (CONTROL_HZ * CHIRP_SECONDS)
        if phase >= 1:
            self.chirp_start = None
            return 0.0
        return math.sin(math.pi * phase)

    def trigger_skill(self, skill: str) -> None:
        if skill not in self.skill_ticks:
            raise ValueError(f"unknown skill {skill}")
        if self.world.paused:
            raise ValueError("仿真已暂停，请先继续")
        if not self.enabled:
            raise ValueError("电机未使能，请先点击使能")
        if self.skill_name:
            raise ValueError("上一个动作尚未结束，请等动作完成后再试")
        if skill in EPISODES:
            if self.sit_requested:
                raise ValueError("请先用「坐 / 站」站起，再执行动作")
            if skill not in self.sessions or not self.policy_loaded:
                raise ValueError(f"缺少可用的动作或站立策略，请检查 {skill} 和 velstand 权重")
        if self.world.snapshot().gravity[2] > -0.5:
            raise ValueError("机器人已跌倒，请先复位站立")
        # Use the simulation clock. A paused/slow world must never skip a kick.
        tick = self.world.control_count
        self.skill_start = max(tick, self.ready_tick) if skill in EPISODES else tick
        self.kick_peak = None
        self.last_kick = None
        self.skill_name = skill
        self.skill_phase = "prepare" if self.skill_start > tick else "active"
        if skill == "sit_toggle":
            # alpha_sitstand uses twist.vx as a posture flag. The training
            # manifest specifies a two-second ramp, so never step the flag from
            # stand to sit in one control tick.
            self.sit_target = 1.0 if self.sit_flag < 0.5 else 0.0
            self.sit_requested = self.sit_target > 0.5
            self.sit_start = tick

    def _select_policy(self, tick: int) -> str:
        if self.skill_name:
            elapsed = tick - self.skill_start
            duration = self.skill_ticks[self.skill_name]
            if elapsed < 0:
                return "velstand"
            if elapsed < duration:
                self.skill_phase = "active"
                if self.skill_name in self.emotions:
                    sit_at = self.emotions[self.skill_name].sit_at
                    if sit_at is not None and elapsed / CONTROL_HZ >= sit_at and not self.sit_requested:
                        self.sit_requested = True
                        self.sit_target = 1.0
                        self.sit_start = tick
                    return "sitstand" if self.sit_requested else "velstand"
                return "sitstand" if self.skill_name == "sit_toggle" else self.skill_name
            if elapsed < duration + RECOVERY.get(self.skill_name, 0):
                if elapsed == duration and self.kick_peak is not None:
                    self.last_kick = {"skill": self.skill_name, "height_m": self.kick_peak}
                self.skill_phase = "recover"
                return "velstand"
            self.skill_name = self.skill_phase = ""
        return "sitstand" if self.sit_requested else "velstand"

    def _fallback_action(self, snap: WorldSnapshot) -> np.ndarray:
        t = snap.t
        gait = float(self.command[0])
        turn = float(self.command[2])
        action = np.zeros(14, dtype=np.float32)
        phase = math.sin(2.0 * math.pi * 1.25 * t)
        if abs(gait) > 0.01 or abs(turn) > 0.01:
            action[2] = 0.12 * phase * np.sign(gait if abs(gait) > 0.01 else turn)
            action[3] = -0.18 * abs(phase)
            action[4] = -action[2]
            action[9] = -action[2]
            action[10] = 0.18 * abs(phase)
            action[11] = action[2]
            action[12] = -action[2]
        return action

    def _infer_action(self, snap: WorldSnapshot, opening: float, head: np.ndarray, body: np.ndarray) -> np.ndarray:
        if self.sit_flag != self.sit_target:
            progress = min(1.0, max(0.0, (self.world.control_count - self.sit_start) / SKILL_TICKS["sit_toggle"]))
            self.sit_flag = float(self.sit_flag + (self.sit_target - self.sit_flag) * min(1.0, progress * 0.35 + 0.05))
            if abs(self.sit_flag - self.sit_target) < 0.01:
                self.sit_flag = self.sit_target
        active = self.policy_name
        command = np.zeros_like(self.command) if self.skill_name else self.command.copy()
        if active == "sitstand":
            # Sit/stand has its own command convention and should not destroy
            # the operator's walking command when the skill finishes.
            command[:] = 0.0
            command[0] = self.sit_flag
        if active == "ground_pick":
            phase = (self.world.control_count - self.skill_start) / (4.0 * CONTROL_HZ) * 2.0 * math.pi
            command[:2] = [math.cos(phase), math.sin(phase)]
        joints = snap.joints
        if active in KICKS and self.world.control_count - self.skill_start < KICK_REFERENCE_TICKS:
            # The episodic network starts from STAND. Reference its initial
            # joint deltas to the actual stance left by the previous step.
            # Keep MuJoCo state, velocity, balance and action feedback live.
            if self.world.control_count == self.skill_start:
                self.kick_offset = np.clip(joints - DEFAULT_POSITION, -0.4, 0.4)
            joints = joints - self.kick_offset
        obs = self.obs.build(snap.gyro, snap.gravity, joints, snap.velocities, command, head, body)
        session = self.sessions[active] if active in EPISODES else self.sessions.get(active, self.session)
        if session is None:
            action = self._fallback_action(snap)
        else:
            input_name = session.get_inputs()[0].name
            output = session.run(None, {input_name: obs.reshape(1, -1)})[0]
            action = np.asarray(output, dtype=np.float32).reshape(-1)[:14]
        # v11 episodic actions and their feedback can exceed 1 radian. The final
        # actuator limits still apply in PhysicsWorld.set_targets.
        if active not in EPISODES:
            action = np.clip(action, -1.0, 1.0)
        self.obs.remember(action)
        self.last_action[:] = action
        return action

    def control_tick(self) -> None:
        if not self.enabled or self.world.paused:
            return
        snap = self.world.snapshot()
        tick = self.world.control_count
        if self.skill_name and self._fallen(snap):
            self.stop()
        self.policy_name = self._select_policy(tick)
        if self.last_kick and tick - self.skill_start >= 2 * CONTROL_HZ:
            self.last_kick = None
        if self.skill_name not in EPISODES and (self.policy_name != "velstand" or np.any(self.command)):
            self.ready_tick = tick + 1 + SETTLE_TICKS
        chirp = self._chirp_opening(tick)
        opening = max(self.mouth_open, chirp)
        head, body = self.head, self.body_pose
        elapsed = (tick - self.skill_start) / CONTROL_HZ
        if self.skill_name in self.emotions:
            head, body, beak = self.emotions[self.skill_name].frame(elapsed)
            opening = max(opening, beak)
        elif self.skill_name in EPISODES:
            head, body = np.zeros_like(head), np.zeros_like(body)
            if self.policy_name == "ground_pick":
                # The 14-output v11 policy reaches down but does not own the jaw.
                # Open on descent and close before the head comes back up.
                opening = max(opening, float(np.interp(elapsed, [.24, .62, 1.16, 1.50], [0, 1, 1, 0])))
        action = self._infer_action(snap, opening, head, body)
        trunk_z = None
        if self.policy_name == "sitstand":
            # The repository's SIT keyframe is collision-aware and is much
            # safer to interpolate than a one-tick posture-bit jump. It also
            # keeps the visual and MuJoCo pose physically consistent.
            blend = float(np.clip(self.sit_flag, 0.0, 1.0))
            targets = (1.0 - blend) * np.asarray(DEFAULT_POSITION, dtype=np.float64) + blend * np.asarray(SIT_POSITION, dtype=np.float64)
            trunk_z = 0.12 - 0.05 * blend
            # A sitting duck still looks around. Move the head before freezing
            # the held pose, otherwise only the ghost responds to head commands.
            neutral = np.asarray(DEFAULT_POSITION)[5:9]
            desired = np.clip(neutral + head, [-1.57, -1.57, -2.96, -.436], [1.047, 1.57, 2.96, .436])
            targets[5:9] = 0.7 * snap.joints[5:9] + 0.3 * desired
        else:
            self.world.set_hold_pose(False)
            targets = np.asarray(DEFAULT_POSITION, dtype=np.float64)
            if self.policy_name in KICKS:
                height = self.world.foot_height("left" if self.policy_name == "kick_left" else "right")
                if height is not None:
                    self.kick_peak = max(self.kick_peak or 0.0, height)
                targets[list(POLICY_INDICES)] += action
                targets = 0.7 * targets + 0.3 * snap.targets
                # Bring the feet back toward the centre during the swing.
                # With the BAM delay an uncorrected landing spreads the feet
                # enough to prevent the next kick from leaving the ground.
                if 0.18 <= (tick - self.skill_start) / CONTROL_HZ < 0.34:
                    left, right = HIP_ROLL
                    targets[left] -= 0.24
                    targets[right] += 0.24
            elif self.policy_name in {"ground_pick", "roulade"}:
                targets[list(POLICY_INDICES)] += action
                targets = 0.7 * targets + 0.3 * snap.targets
                # robotd uses a separate head filter (0.5) for these policies.
                targets[5:9] = 0.5 * (np.asarray(DEFAULT_POSITION)[5:9] + action[5:9] + snap.targets[5:9])
            else:
                targets[list(POLICY_INDICES)] += 0.9 * action.astype(np.float64)
        # The jaw must also move in held poses, including seated chirps.
        targets[MOUTH_INDEX] = MOUTH_CLOSED + (MOUTH_OPEN - MOUTH_CLOSED) * opening
        if trunk_z is not None:
            self.world.set_kinematic_pose(targets, trunk_z=trunk_z)
            self.world.set_hold_pose(True)
        if self.policy_name == "velstand" and self.skill_name not in EPISODES:
            targets[5:9] = 0.5 * targets[5:9] + 0.5 * (np.asarray(DEFAULT_POSITION)[5:9] + head)
        if chirp and self.policy_name == "velstand" and not self.skill_name:
            # Positive pitch lowers the bill in this MJCF. Keep the small
            # head lift out of skills that control their own head posture.
            targets[HEAD_PITCH] = max(-math.pi / 2, targets[HEAD_PITCH] - 0.175 * chirp)
        self.world.set_targets(targets)
        self.world.control_count += 1

    def _fallen(self, snap: WorldSnapshot) -> bool:
        # A commanded roll crosses upside down. Only the one-second policy
        # window allows this, never its preparation or recovery.
        rolling = self.skill_name == "roulade" and self.skill_phase == "active"
        return bool(snap.gravity[2] > -0.5 and not rolling)

    def state(self) -> dict[str, Any]:
        snap = self.world.snapshot()
        applied = self.command.copy()
        if not self.enabled or self.skill_name or self.sit_requested or self.world.paused:
            applied[:] = 0
        return {
            "t": snap.t,
            "t_ns": int(snap.t * 1e9),
            "policy": self.policy_name,
            "skill": self.skill_name,
            "skill_phase": self.skill_phase,
            "skill_elapsed": max(0, self.world.control_count - self.skill_start) / CONTROL_HZ if self.skill_name else 0,
            "seated": self.sit_requested,
            "chirping": self.chirp_start is not None,
            "last_kick": self.last_kick,
            "paused": self.world.paused,
            "move": {"requested": self.command.tolist(), "applied": applied.tolist(), "limited_by": []},
            "head": self.head.tolist(),
            "safety": {
                "fallen": self._fallen(snap),
                "limp": not self.enabled,
                "gravity": snap.gravity.tolist(),
                "gain": self.world.gain if self.enabled else 0,
                "picked_up": bool(snap.position[2] > 0.3),
            },
            "loop": {"hz": self.loop_hz, "missed": 0},
            "joints": snap.joints.tolist(),
            "targets": snap.targets.tolist(),
            "velocities": snap.velocities.tolist(),
            "currents_ma": snap.currents_ma.tolist(),
            "imu": {"gyro": snap.gyro.tolist(), "quat": snap.quat.tolist(), "frame": "world"},
            "odom": {"position": snap.position.tolist(), "yaw": snap.yaw},
        }

    def model(self) -> dict[str, Any]:
        skeleton = [
            {"name": "trunk", "parent": None, "joint": None},
            {"name": "left_leg", "parent": "trunk", "joint": 0},
            {"name": "right_leg", "parent": "trunk", "joint": 10},
            {"name": "head", "parent": "trunk", "joint": 5},
        ]
        return {"asset": "microduck", "trunk_height_m": 0.12, "joint_names": list(JOINT_NAMES), "skeleton": skeleton}

    @property
    def loop_hz(self) -> float:
        return 0.0 if self.world.paused else CONTROL_HZ * self.world.rtf

    def health(self) -> dict[str, Any]:
        snap = self.world.snapshot()
        return {
            "healthy": self.policy_loaded,
            "degraded": not self.policy_loaded,
            "reason": "" if self.policy_loaded else "velstand unavailable, fallback controller active",
            "battery": {"voltage": 7.4, "percent": 82},
            "motors": {"online": 15, "total": 15},
            "cpu_temp_c": 32.0,
            "cpu_throttle": False,
            "control_loop": {"hz": self.loop_hz, "missed": 0},
            "bus": {"missing": []},
            "imu": {"ready": True, "frozen": False, "missing": False},
            "fallen": self._fallen(snap),
        }

    def sim_info(self) -> dict[str, Any]:
        snap = self.world.snapshot()
        return {
            "scene": "scene_backlash.xml",
            "mode": "standalone",
            "bam_enabled": self.world.bam_enabled,
            "bam_delay": [3, 6],
            "paused": self.world.paused,
            "rtf": 0.0 if self.world.paused else self.world.rtf,
            "sim_time": snap.t,
            "keyframe": self.world.keyframe,
            "gt_trunk_pos": snap.position.tolist(),
            "gt_trunk_quat": snap.quat.tolist(),
        }
