from __future__ import annotations

import numpy as np
import pytest

from microduck_sim.constants import CONTROL_HZ, DECIMATION, MOUTH_INDEX
from microduck_sim.controller import PolicyController
from microduck_sim.emotions import EMOTION_DIR
from microduck_sim.physics import PhysicsWorld


@pytest.fixture(scope="module")
def controller():
    return PolicyController(PhysicsWorld())


def tick(sim):
    sim.world.step(DECIMATION)
    sim.control_tick()
    assert not sim.state()["safety"]["fallen"]


@pytest.fixture
def sim(controller):
    controller.world.reset()
    controller.world.rng = np.random.default_rng(7)
    controller.reset()
    controller.enabled = True
    for _ in range(CONTROL_HZ):
        tick(controller)
    return controller


def play(sim, name):
    sim.trigger_skill(name)
    for _ in range(10 * CONTROL_HZ):
        tick(sim)
        if not sim.skill_name:
            return
        assert sim.state()["move"]["applied"] == [0, 0, 0]
        yield sim.world.snapshot()
    pytest.fail(f"{name} did not finish")


@pytest.mark.parametrize("name", [
    "yes", "yes_fast", "no", "curious", "mmh", "laugh", "excited", "mock",
    "defiant", "impatient", "angry", "sad", "devastated",
])
def test_emotion_drives_head_and_beak(sim, name):
    assert (EMOTION_DIR / f"{name}.wav").is_file()
    sim.set_move(0.1, 0, 0)
    joints = np.array([snap.joints for snap in play(sim, name)])
    assert np.max(np.ptp(joints[:, 5:9], axis=0)) > 0.08
    assert np.ptp(joints[:, MOUTH_INDEX]) > 0.1
    assert sim.sit_requested == (name == "devastated")
    assert sim.state()["move"]["applied"][0] == pytest.approx(0 if sim.sit_requested else 0.1)


def test_ground_pick_reaches_down_closes_beak_and_returns(sim):
    path = np.array([(sim.world.data.site("mouth_tip").xpos[2], snap.joints[MOUTH_INDEX])
                     for snap in play(sim, "ground_pick")])
    assert path[:, 0].min() < 0.04
    assert np.any((path[:, 0] < 0.06) & (path[:, 1] > 0.25))
    assert np.any((path[:, 0] < 0.06) & (path[:, 1] < 0.0))
    assert path[-1, 0] > 0.16 and path[-1, 1] < 0.0


def test_forward_roll_rotates_one_turn_and_recovers(sim):
    sim.set_move(0.2, 0, 0)
    for _ in range(CONTROL_HZ):
        tick(sim)
    path = np.array([(snap.gyro[1], snap.gravity[2], snap.position[0])
                     for snap in play(sim, "roulade")])
    turns = np.sum(path[:, 0]) / (2 * np.pi * CONTROL_HZ)
    assert 0.85 < turns < 1.15
    assert path[:, 1].max() > 0.9 and path[-1, 1] < -0.9
    assert path[-1, 2] - path[0, 2] > 0.25
    sim.world.data.joint("trunk_base_freejoint").qpos[3:] = (0, 1, 0, 0)
    assert sim.state()["safety"]["fallen"] and sim.health()["fallen"]


def test_seated_head_and_motion_guards(sim):
    list(play(sim, "sit_toggle"))
    sim.set_head(0, -0.25, 0.4, 0.1)
    for _ in range(20):
        tick(sim)
    assert sim.world.snapshot().joints[7] > 0.35
    assert sim.world.snapshot().joints[6] < 0.2
    for name in ("roulade", "ground_pick"):
        with pytest.raises(ValueError, match="站起"):
            sim.trigger_skill(name)
    sim.trigger_skill("laugh")
    tick(sim)
    sim.stop()
    assert sim.sit_requested and not sim.skill_name
