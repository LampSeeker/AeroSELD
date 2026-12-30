"""Fuse azimuth/elevation rays in east-north-up metres."""

from itertools import combinations

import numpy as np


def rays(origins, bearings):
    labels = [label for label, bearing in bearings.items() if bearing is not None]
    if not labels:
        return labels, np.empty((0, 3)), np.empty((0, 3)), np.empty(0)
    angles = np.radians([[bearings[label]["azimuth_deg"], bearings[label]["elevation_deg"]]
                         for label in labels])
    azimuth, elevation = angles.T
    horizontal = np.cos(elevation)
    directions = np.column_stack((horizontal * np.cos(azimuth), horizontal * np.sin(azimuth),
                                  np.sin(elevation)))
    weights = np.array([max(.1, bearings[label]["confidence"]) for label in labels])
    return labels, np.array([origins[label] for label in labels]), directions, weights


def fit(origins, directions, weights, min_determinant):
    center = origins.mean(axis=0)
    projectors = np.eye(3) - directions[:, :, None] * directions[:, None, :]
    weights = weights / weights.sum()
    normal = np.einsum("i,ijk->jk", weights, projectors)
    if np.linalg.det(normal) <= min_determinant:
        return None
    offset = np.einsum("i,ijk,ik->j", weights, projectors, origins - center)
    return center + np.linalg.solve(normal, offset)


def residuals(point, origins, directions):
    offsets = point - origins
    along = np.einsum("ij,ij->i", offsets, directions)
    across = np.linalg.norm(offsets - along[:, None] * directions, axis=1)
    return along, across


def baseline_fix(origins, bearings, max_path_m):
    _, stations, directions, _ = rays(origins, bearings)
    if len(stations) < 2:
        return None
    point = fit(stations, directions, np.ones(len(stations)), .0001)
    if point is None:
        return None
    along, across = residuals(point, stations, directions)
    if np.any((along < 0) | (along > max_path_m)) or np.mean(across**2) > 6**2:
        return None
    return point


def robust_fix(origins, bearings, max_path_m, ground_z_m):
    labels, stations, directions, weights = rays(origins, bearings)
    quorum = 4
    if len(labels) < quorum:
        return None, []

    def consensus(point):
        along, across = residuals(point, stations, directions)
        angle = np.degrees(np.arctan2(across, along))
        keep = (along > 0) & (np.hypot(along, across) <= max_path_m) & (angle <= 5.)
        return keep, angle

    best_key, best_point, best_inliers = None, None, None
    for pair in combinations(range(len(labels)), 2):
        indexes = list(pair)
        point = fit(stations[indexes], directions[indexes], weights[indexes], 1e-5)
        if point is None or point[2] < ground_z_m:
            continue
        inliers, angle = consensus(point)
        if inliers.sum() < quorum:
            continue
        key = (inliers.sum(), -np.average(angle[inliers]**2, weights=weights[inliers]))
        if best_key is None or key > best_key:
            best_key, best_point, best_inliers = key, point, inliers

    if best_point is None:
        return None, []

    for _ in range(3):
        distance = np.linalg.norm(stations[best_inliers] - best_point, axis=1)
        angular_weights = weights[best_inliers] / np.maximum(30., distance)**2
        point = fit(stations[best_inliers], directions[best_inliers], angular_weights, 1e-5)
        if point is None or point[2] < ground_z_m:
            return None, []
        inliers, _ = consensus(point)
        if inliers.sum() < quorum:
            return None, []
        best_point = point
        if np.array_equal(inliers, best_inliers):
            break
        best_inliers = inliers
    return best_point, [label for label, keep in zip(labels, best_inliers) if keep]
