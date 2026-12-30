"""Protect the Nanbara viewing direction and the shared outline."""

import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PROFILE = json.loads((ROOT / "kojima.json").read_text())


class CoastTest(unittest.TestCase):
    def test_ridge_viewed_from_nanbara(self):
        ridge = PROFILE["ridge"]
        angles = [p[0] for p in ridge]
        self.assertEqual(angles, sorted(set(angles)))
        self.assertAlmostEqual(angles[0], 280.01, delta=0.03)
        self.assertAlmostEqual(angles[-1], 297.83, delta=0.03)
        edge = max(ridge, key=lambda p: p[1])
        self.assertAlmostEqual(edge[0], 289.03, delta=0.05)
        self.assertAlmostEqual(edge[1], 5.436, delta=0.015)
        self.assertAlmostEqual(edge[1] / (angles[-1] - angles[0]), 0.305, delta=0.004)
        self.assertTrue(all(0 <= h < 0.05 for h in (ridge[0][1], ridge[-1][1])))

    def test_low_rocks_to_the_left_and_stepped_southern_shoulder(self):
        ridge = PROFILE["ridge"]
        rocks = PROFILE["rocks"]
        self.assertTrue(all(az < ridge[0][0] and 0 <= h <= 0.11 for az, h in rocks))
        bumps = [
            (a, h)
            for i, (a, h) in enumerate(rocks[1:-1], 1)
            if h > 0.08 and h > max(rocks[i - 1][1], rocks[i + 1][1])
        ]
        self.assertEqual(len(bumps), 2)
        heights = [min(ridge, key=lambda p: abs(p[0] - az))[1] for az in (285.0, 293.0)]
        self.assertGreater(heights[0], heights[1] + 1.0)
