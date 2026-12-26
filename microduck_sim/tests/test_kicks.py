from __future__ import annotations

import numpy as np
import pytest

from microduck_sim.constants import DECIMATION
from microduck_sim.controller import PolicyController
from microduck_sim.physics import PhysicsWorld
from microduck_sim.rpc_server import RobotRpcServer


@pytest.fixture(scope="module")
def controller():
    return PolicyController(PhysicsWorld())


@pytest.fixture
def sim(controller):
    world = controller.world
    world.set_paused(False)
    world.reset()
    world.rng = np.random.default_rng(7)
    controller.reset()
    controller.enabled = True
    return controller


def tick(sim):
    sim.world.step(DECIMATION)
    sim.control_tick()
    assert not sim.state()["safety"]["fallen"]


@pytest.mark.parametrize("vx", [0, 0.4])
def test_kicks_lift_and_extend_the_requested_foot(sim, vx):
    sim.set_move(vx, 0, 0)
    for _ in range(50):
        tick(sim)
    sim.set_head(0.3, -0.1, 0.2, 0)
    for side in ("left", "right", "right", "left"):
        skill = "kick_" + side
        sim.trigger_skill(skill)
        path = []
        for _ in range(60):
            tick(sim)
            if not sim.skill_name:
                break
            assert sim.state()["move"]["applied"] == [0, 0, 0]
            if sim.policy_name == skill:
                snap = sim.world.snapshot()
                foot = sim.world.data.site(side + "_foot").xpos
                forward = np.array([np.cos(snap.yaw), np.sin(snap.yaw)])
                path.append(((foot - snap.position)[:2] @ forward, foot[2]))
        assert not sim.skill_name
        assert len(path) == 25
        extent, height = np.max(path, axis=0)
        assert extent > 0.04 and height > 0.03
        result = sim.state()["last_kick"]
        assert result["skill"] == skill
        assert result["height_m"] == pytest.approx(height)
        assert sim.state()["move"]["applied"][0] == pytest.approx(vx)


def test_no_silent_acceptance_or_preemption(sim, monkeypatch):
    sim.enabled = False
    with pytest.raises(ValueError, match="使能"):
        sim.trigger_skill("kick_left")
    sim.enabled = True
    sim.reset(seated=True)
    with pytest.raises(ValueError, match="站起"):
        sim.trigger_skill("kick_right")
    sim.reset()
    monkeypatch.delitem(sim.sessions, "kick_left")
    with pytest.raises(ValueError, match="权重"):
        sim.trigger_skill("kick_left")
    sim.trigger_skill("kick_right")
    assert sim.skill_phase == "prepare"
    with pytest.raises(ValueError, match="尚未结束"):
        sim.trigger_skill("kick_left")
    assert sim.skill_name == "kick_right"
    sim.stop()
    for _ in range(40):
        tick(sim)
        assert sim.policy_name == "velstand" and not sim.skill_name


def test_pause_freezes_skill_and_control_clock(sim):
    world = sim.world
    with RobotRpcServer(("127.0.0.1", 0), sim) as server:
        world.set_paused(True)
        with pytest.raises(ValueError, match="暂停"):
            sim.trigger_skill("kick_left")
        world.set_paused(False)
        sim.trigger_skill("kick_left")
        for _ in range(30):
            tick(sim)
        assert sim.policy_name == "kick_left"
        world.set_paused(True)
        before = sim.state()
        for _ in range(200):
            server.tick_once()
        assert world.control_count == 30
        assert sim.state() == before
        world.set_paused(False)
        for _ in range(30):
            tick(sim)
        assert sim.state()["last_kick"]["height_m"] > 0.03
        assert not sim.skill_name
