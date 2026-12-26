from __future__ import annotations

import numpy as np

from microduck_sim.constants import DEFAULT_POSITION, JOINT_NAMES
from microduck_sim.obs import ObservationBuilder


def test_legacy_observation_layout_is_61d() -> None:
    obs = ObservationBuilder()
    value = obs.build(np.zeros(3), np.array([0, 0, -1]), np.asarray(DEFAULT_POSITION), np.zeros(15), np.zeros(3), np.zeros(4), np.zeros(3))
    assert value.shape == (61,)
    assert np.allclose(value[:3], 0)
    assert np.allclose(value[3:6], [0, 0, -1])
    assert np.allclose(value[6:], 0)


def test_wire_protocol_has_15_joints() -> None:
    assert len(JOINT_NAMES) == 15
    assert JOINT_NAMES[9] == "mouth"
