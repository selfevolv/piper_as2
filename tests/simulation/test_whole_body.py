"""Physical servo regressions and independent tangent-space checks."""

from pathlib import Path
import sys
import unittest
from unittest.mock import patch
import mujoco as mj
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "workstation"))
from simulation.runtime.mobile import Mobile
from simulation.scenes.piper_model import CACHE
from simulation.runtime.whole_body import dexterity, ACCEL, PERIOD


@unittest.skipUnless(CACHE.is_dir(), "fetch PiPER assets first")
class WholeBody(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sim = Mobile()

    def setUp(self):
        self.sim.reset()

    def test_projection_and_volume_gradient(self):
        s = self.sim
        m = s.model
        state = mj.MjData(m)
        q = s.data.qpos.copy()
        q[2] = 1.15

        def sample(x):
            state.qpos[:] = x
            mj.mj_forward(m, state)
            j = np.zeros((6, m.nv))
            tcp = state.site("end_effector")
            mj.mj_jacSite(m, state, j[:3], j[3:], tcp.id)
            arm = j[:, s.ik.arm]
            return tcp.xpos.copy(), j, 0.5 * np.linalg.slogdet(arm @ arm.T + 1e-4 * np.eye(6))[1]

        p, j, volume = sample(q)
        proj = s.ik.projection(state)
        gradient = dexterity(j[:, s.ik.arm])[1]
        for i, v in enumerate(proj.T):
            scratch = q.copy()
            mj.mj_integratePos(m, scratch, v.copy(), 1e-6)
            x, _, new = sample(scratch)
            np.testing.assert_allclose((x - p) / 1e-6, j[:3] @ v, atol=1e-6)
            if i >= 3:
                self.assertAlmostEqual((new - volume) / 1e-6, gradient[i - 3], places=4)

    def timing(self, step):
        s = self.sim
        return (f"step={step} mode={s.mode} QP={s.ik.ms:.3f}ms "
                f"period={PERIOD * 1000:g}ms overruns={s.overruns} error={s.error!r}")

    def test_lateral_and_stop(self):
        s = self.sim
        s.command(dict(mode="WHOLE_BODY", target=[0.5, 0.54, 0.53], quat=s.down))
        old = np.zeros(9)
        for step in range(200):
            s.step(10)
            if s.error:
                self.fail(self.timing(step))
            if not np.all(abs(s.ik.u - old) <= ACCEL * PERIOD + 1e-5):
                self.fail(f"{self.timing(step)} previous={old} current={s.ik.u}")
            old = s.ik.u.copy()
        self.assertGreater(s.data.qpos[1], 0.12)
        self.assertLess(np.linalg.norm(s.ee - s.target), 0.01)
        s.command(dict(mode="EMERGENCY_STOP"))
        s.step()
        np.testing.assert_array_equal(s.ik.u, 0)
        with self.assertRaises(ValueError):
            s.command(dict(mode="WHOLE_BODY"))

    def test_takeover_watchdog_and_solver_failure(self):
        s = self.sim
        s.command(dict(mode="AUTO"))
        s.command(dict(mode="MANUAL", velocity=[0, 0.12, 0]))
        s.step(50)
        self.assertIsNone(s.task)
        self.assertGreater(s.ik.u[1], 0)
        s.step(55)
        self.assertEqual(s.mode, "IDLE")
        s.command(dict(mode="ARM_ONLY"))
        with patch("qpsolvers.solve_qp", return_value=None):
            s.step(10)
        self.assertEqual(s.mode, "RECOVERY")
        np.testing.assert_array_equal(s.ik.u, 0)

    def test_late_commands_never_reach_actuators(self):
        s = self.sim
        s.command(dict(mode="WHOLE_BODY", target=[0.5, 0.4, 0.53]))
        with patch.object(s.ik, "solve", side_effect=TimeoutError("late")):
            s.step(10)
            np.testing.assert_array_equal(s.ik.u, 0)
            self.assertEqual(s.mode, "WHOLE_BODY")
            s.step(10)
            self.assertEqual(s.mode, "RECOVERY")
            self.assertEqual(s.overruns, 2)

    def test_transfer(self):
        s = self.sim
        s.command(dict(mode="AUTO"))
        lifted = False
        for step in range(800):
            s.step(10)
            if s.error:
                self.fail(self.timing(step))
            lifted |= bool(s.grip() and s.obj[2] > 0.54)
            if s.mode == "IDLE":
                break
        self.assertTrue(lifted)
        self.assertFalse(s.grip())
        self.assertEqual(s.task.phase, "done")
        self.assertLess(np.linalg.norm(s.obj - s.place), 0.02)
