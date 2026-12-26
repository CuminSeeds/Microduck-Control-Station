from contextlib import contextmanager
import json
import socket
import threading

import numpy as np
import pytest

from microduck_sim.body_server import BodyServer
from microduck_sim.controller import PolicyController
from microduck_sim.physics import PhysicsWorld
from microduck_sim.rpc_server import RobotRpcServer


@contextmanager
def running(server_type):
    world = PhysicsWorld()
    controller = PolicyController(world, use_onnx=False)
    with server_type(("127.0.0.1", 0), controller) as server:
        worker = threading.Thread(target=server.serve_forever, args=(.01,), daemon=True)
        worker.start()
        try:
            with socket.create_connection(server.server_address, timeout=2) as client:
                with client.makefile("rwb", buffering=0) as stream:
                    def send(msg):
                        stream.write((json.dumps(msg) + "\n").encode())
                        return json.loads(stream.readline())
                    yield world, stream, send
        finally:
            server.shutdown()
            worker.join(2)


def test_rpc_stream_recovers_from_bad_lines():
    with running(RobotRpcServer) as (_, stream, send):
        for n, method in enumerate(("robot.head", "robot.mouth", "robot.pose")):
            response = send({"method": method, "id": n})
            assert response["id"] == n and response["result"]["accepted"]
            stream.write(b'{\n')
            error = json.loads(stream.readline())
            assert error["id"] is None and error["error"]["code"] == -32700
        stream.write(b'{"method":"invalid_notification"}\n')
        assert send({"method": "hello", "id": 4})["id"] == 4
        assert "error" in send({"method": "robot.move", "id": 5, "params": {"vx": "NaN"}})


def test_paused_step_advances_one_control_cycle():
    with running(RobotRpcServer) as (world, _, send):
        def call(method, **params):
            return send({"method": method, "id": 1, "params": params})["result"]
        call("sim.pause", paused=True)
        call("sim.reset", keyframe="SIT")
        before = call("sim.info")
        assert before["keyframe"] == "SIT" and before["rtf"] == 0
        assert call("robot.enable", toggle=True)["enabled"]
        call("sim.step", ticks=1)
        assert world.control_count == 1 and world.paused
        assert call("sim.info")["sim_time"] - before["sim_time"] == pytest.approx(.02)
        assert not call("robot.enable", on=True, toggle=True)["enabled"]


def test_body_commands_gain_and_pose_hold():
    with running(BodyServer) as (world, _, send):
        assert send({"op": "gain", "kp": 180}) == {}
        assert world.bam_controller.model.actuator.kp == 180
        before = world.snapshot()
        position = before.position.copy()
        assert send({"op": "write", "targets": [[0]] * 15}).get("error")
        assert send({"op": "write", "targets": before.joints.tolist()}) == {}
        send({"op": "torque", "on": True})
        world.push(.1, 0)
        world.step(10)
        np.testing.assert_equal(before.position, position)
        held = world.data.qpos.copy()
        assert not np.allclose(held, world._held_qpos)
        send({"op": "torque", "on": False})
        world.step(5)
        np.testing.assert_equal(held, world.data.qpos)
        assert len(send({"op": "read"})["positions"]) == 15
