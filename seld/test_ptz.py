import unittest

import numpy as np

from doa import direction
from ptz import FOV, HEIGHT, WIDTH, bounding_box, drone_points, project


class Tests(unittest.TestCase):
    def test_projection_directions(self):
        aim = 120, 30
        center, left, up, edge, behind = project(np.stack([
            direction(120, 30), direction(125, 30), direction(120, 35),
            direction(120, 30) + np.tan(np.radians(FOV / 2)) * direction(30, 0), -direction(120, 30)]), *aim)
        np.testing.assert_allclose(center, [WIDTH / 2, HEIGHT / 2])
        self.assertLess(left[0], WIDTH / 2)
        self.assertLess(up[1], HEIGHT / 2)
        np.testing.assert_allclose(edge, [WIDTH, HEIGHT / 2])
        self.assertTrue(np.isnan(behind).all())

    def test_box_only_when_in_view(self):
        points = drone_points() + 50 * direction(10, 20)
        self.assertIsNotNone(bounding_box(points, 10, 20))
        self.assertIsNone(bounding_box(points, 40, 20))
        self.assertIsNone(bounding_box(points, 190, -20))


if __name__ == "__main__":
    unittest.main()
