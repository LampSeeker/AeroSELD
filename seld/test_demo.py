import unittest

import numpy as np

from demo import HOP, SPEED, in_view, places, sky, spot, steer
from evaluate_ddl import GRID


class Tests(unittest.TestCase):
    def test_camera_turns_the_short_way_at_limited_speed(self):
        west_of_north = np.array([[np.cos(np.radians(350)), np.sin(np.radians(350)), 0]] * 5)
        path = steer(west_of_north, 0.5)
        self.assertTrue(np.all(np.abs((np.diff(path[:, 0]) + 180) % 360 - 180) <= SPEED * HOP / 10 + 1e-9))
        self.assertAlmostEqual(path[-1, 0], 350)

    def test_camera_waits_when_unsure(self):
        np.testing.assert_allclose(steer(np.array([[0.0, 1, 0], [0, 0.1, 0], [0, 0.1, 0]]), 0.5)[1:], [[12, 0]] * 2)

    def test_perfect_aim_keeps_drone_in_view(self):
        label = np.array([[30.0, 50, 20, 288], [200, 40, 10, 288]])
        spots = places(label)
        aim = np.stack([np.degrees(np.arctan2(spots[:, 1], spots[:, 0])), np.degrees(np.arctan2(label[:, 2], label[:, 1]))], 1)
        self.assertEqual(in_view(aim, spots), 1)
        self.assertEqual(in_view(aim + [40, 0], spots), 0)

    def test_sky_picture_agrees_with_marker(self):
        k = 5 * 120 + 40  # 고도 25도, 방위 120도
        scores = np.full(len(GRID), -20.0)
        scores[k] = 0
        x, y = spot(GRID[k].numpy())
        self.assertGreater(np.asarray(sky(scores))[int(round(y)), int(round(x)), 0], 200)


if __name__ == "__main__":
    unittest.main()
