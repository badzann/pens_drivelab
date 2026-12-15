import sys, unittest
from pathlib import Path

root = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(root / "app"), str(root / "tools")]
import numpy as np
from analysis import tune, metrics
from timeline import Timeline


class Checks(unittest.TestCase):
    def test_clocks(self):
        c = Timeline()
        c.add(65535, 2**32 - 10000, 1)
        self.assertFalse(c.add(0, 10000, 1))
        self.assertEqual(c.elapsed, 20000)
        c.add(2, 50000, 1)
        self.assertEqual(c.lost, 1)
        self.assertTrue(c.add(0, 20000, 2))
        self.assertEqual(c.elapsed, 0)

    def rows(self):
        t = np.arange(800) * 0.02
        phase = np.where(t < 3, 1, np.where(t < 12, 2, 3))
        y = (
            400
            + 400 * (-np.expm1(-np.maximum(0, t - 3.06) / 0.3))
            + 400 * np.expm1(-np.maximum(0, t - 12.06) / 0.3)
        )
        rows = np.zeros((len(t), 13))
        rows[:, 0] = np.arange(len(t))
        rows[:, 1] = np.round(t * 1e6)
        rows[:, 7] = y * 10
        rows[:, 9] = np.where(phase == 2, 200, 100)
        rows[:, 12] = 64 * phase + 256 * np.isin(np.arange(len(t)), [150, 600])
        return rows

    def test_fit_metrics(self):
        rows = self.rows()
        model, g, r = tune([rows] * 3, True)
        np.testing.assert_allclose(model, [1, 0.3, 0.06], atol=0.0001)
        self.assertAlmostEqual(g[2], 0.3 / (3 * 0.07) * 0.07 / 3, places=4)
        self.assertGreater(r, 0.999)
        self.assertAlmostEqual(
            metrics(rows, 800, 400)["rise_s"], 0.3 * np.log(9), places=2
        )

    def test_flat_refused(self):
        rows = self.rows()
        rows[:, 7] = 0
        with self.assertRaises(ValueError):
            tune([rows] * 3)


if __name__ == "__main__":
    unittest.main()
