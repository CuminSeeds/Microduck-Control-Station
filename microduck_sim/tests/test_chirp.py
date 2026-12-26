from __future__ import annotations

import json
import socket
import threading

import numpy as np
import pytest

from microduck_sim.constants import DECIMATION, MOUTH_CLOSED, MOUTH_INDEX, MOUTH_OPEN
from microduck_sim.controller import PolicyController
from microduck_sim.physics import PhysicsWorld
from microduck_sim.rpc_server import RobotRpcServer


def step(controller, ticks):
    for _ in range(ticks):
        controller.world.step(DECIMATION)
        controller.control_tick()


def test_chirp_rpc_drives_jaw_then_releases_it():
    controller = PolicyController(PhysicsWorld())
    controller.enabled = True
    step(controller, 50)
    with RobotRpcServer(("127.0.0.1", 0), controller) as server:
        # Step by hand so the integration test doesn't depend on wall time.
        threading.Thread(target=server.handle_request, daemon=True).start()
        with socket.create_connection(server.server_address, timeout=3) as sock:
            sock.sendall(b'{"jsonrpc":"2.0","id":1,"method":"robot.sound","params":{"tag":"chirp"}}\n')
            with sock.makefile("rb") as reader:
                assert json.loads(reader.readline())["result"]["accepted"]
    assert controller.state()["chirping"]
    angles = []
    for _ in range(50):
        step(controller, 1)
        state = controller.state()
        angles.append(state["joints"][MOUTH_INDEX])
        assert MOUTH_CLOSED <= state["targets"][MOUTH_INDEX] <= MOUTH_OPEN
        assert not state["safety"]["fallen"]
    assert max(angles) > np.deg2rad(18)
    assert angles[-1] < np.deg2rad(2)
    assert state["targets"][MOUTH_INDEX] == pytest.approx(MOUTH_CLOSED)
    assert not state["chirping"]


def test_seated_chirp_and_manual_mouth_are_independent():
    world = PhysicsWorld()
    controller = PolicyController(world, use_onnx=False)
    world.reset("SIT")
    controller.reset(seated=True)
    controller.trigger_chirp()
    assert not controller.state()["chirping"]
    controller.enabled = True
    world.set_paused(True)
    controller.trigger_chirp()
    assert not controller.state()["chirping"]
    world.set_paused(False)
    controller.trigger_chirp()
    step(controller, 11)
    assert controller.state()["joints"][MOUTH_INDEX] > 0.5
    controller.set_mouth(1.0)
    step(controller, 20)
    assert not controller.state()["chirping"]
    assert controller.state()["joints"][MOUTH_INDEX] == pytest.approx(MOUTH_OPEN)
    controller.set_mouth(0.0)
    step(controller, 1)
    assert controller.state()["joints"][MOUTH_INDEX] == pytest.approx(MOUTH_CLOSED)
    controller.trigger_chirp()
    controller.stop()
    step(controller, 1)
    assert not controller.state()["chirping"]
    assert controller.state()["joints"][MOUTH_INDEX] == pytest.approx(MOUTH_CLOSED)
