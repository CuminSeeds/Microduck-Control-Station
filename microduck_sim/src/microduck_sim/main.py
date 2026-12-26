from __future__ import annotations

import argparse
import threading

from .body_server import BodyServer
from .constants import SCENE_PATH, TIMESTEP
from .controller import PolicyController
from .physics import PhysicsWorld
from .rpc_server import RobotRpcServer


def main() -> None:
    parser = argparse.ArgumentParser(description="Microduck MuJoCo simulator")
    parser.add_argument("--mode", choices=("standalone", "body-server"), default="standalone")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=None)
    parser.add_argument("--scene", default=str(SCENE_PATH))
    parser.add_argument("--no-bam", action="store_true", help="skip the BAM marker and use XML actuators")
    parser.add_argument("--no-onnx", action="store_true", help="use the deterministic fallback controller")
    args = parser.parse_args()

    world = PhysicsWorld(args.scene, no_bam=args.no_bam)
    controller = PolicyController(world, use_onnx=not args.no_onnx and args.mode == "standalone")
    if args.mode == "standalone":
        server = RobotRpcServer((args.host, args.port or 9877), controller)
        print(f"Microduck simulator listening on {args.host}:{args.port or 9877}")
    else:
        server = BodyServer((args.host, args.port or 7801), controller)
        print(f"Microduck body-server listening on {args.host}:{args.port or 7801}")
    physics = threading.Thread(target=server.run_physics if isinstance(server, RobotRpcServer) else _run_body_physics, args=(server, controller) if isinstance(server, BodyServer) else (), daemon=True)
    physics.start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        if isinstance(server, RobotRpcServer):
            server.close()
        else:
            server.shutdown()
            server.server_close()


def _run_body_physics(server: BodyServer, controller: PolicyController) -> None:
    import time

    next_tick = time.perf_counter()
    while True:
        controller.world.step(1)
        # In body mode only robotd writes targets. A local policy would
        # overwrite the external command every four physics steps.
        next_tick += TIMESTEP
        delay = next_tick - time.perf_counter()
        if delay > 0:
            time.sleep(delay)
        elif delay < -.25:
            next_tick = time.perf_counter()


if __name__ == "__main__":
    main()
