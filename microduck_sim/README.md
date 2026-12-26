# Microduck MuJoCo Simulator

This package runs the checked-in `scene_backlash.xml` model at a 5 ms physics step and exposes a
robotd-compatible JSON-RPC 2.0 NDJSON endpoint on port `9877`.

```powershell
py -3.12 -m pip install -e ./assets/vendor/bam -e ./microduck_sim
py -3.12 -m microduck_sim --mode standalone
```

The simulator loads `assets/policies/v11/velstand.onnx` and the local BAM package automatically.
Use `--no-bam` or `--no-onnx` when diagnosing the physical model. The `--mode body-server` option
serves the official `robotd --sim` body protocol on port `7801`.

Useful protocol calls include `robot.model`, `robot.health`, `robot.subscribe`, `robot.move`,
`robot.init`, `robot.enable`, `sim.info`, `sim.reset`, `sim.push`, and `sim.pause`.
