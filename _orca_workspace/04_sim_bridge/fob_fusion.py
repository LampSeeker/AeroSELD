"""Fuse distributed 7-node Multi-ACCDOA classifications & azimuth/elevation rays in ENU metres."""

from __future__ import annotations

from itertools import combinations
import numpy as np

CLASS_NAMES = (
    "Quadcopter_Small",
    "FixedWing_UAV",
    "Helicopter_Heavy",
    "Ambient_Clutter",
)
AIRCRAFT_CLASSES = CLASS_NAMES[:3]
CLUTTER_CLASS = "Ambient_Clutter"


def rays(origins, bearings):
    labels = [label for label, bearing in bearings.items() if bearing is not None]
    if not labels:
        return labels, np.empty((0, 3)), np.empty((0, 3)), np.empty(0)
    angles = np.radians(
        [[bearings[label]["azimuth_deg"], bearings[label]["elevation_deg"]] for label in labels]
    )
    azimuth, elevation = angles.T
    horizontal = np.cos(elevation)
    directions = np.column_stack(
        (horizontal * np.cos(azimuth), horizontal * np.sin(azimuth), np.sin(elevation))
    )
    weights = np.array([max(0.1, float(bearings[label].get("confidence", 0.5))) for label in labels])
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
    point = fit(stations, directions, np.ones(len(stations)), 0.0001)
    if point is None:
        return None
    along, across = residuals(point, stations, directions)
    if np.any((along < 0) | (along > max_path_m)) or np.mean(across**2) > 6**2:
        return None
    return point


def robust_fix(origins, bearings, max_path_m, ground_z_m, quorum: int = 4):
    labels, stations, directions, weights = rays(origins, bearings)
    if len(labels) < quorum:
        return None, []

    def consensus(point):
        along, across = residuals(point, stations, directions)
        angle = np.degrees(np.arctan2(across, along))
        keep = (along > 0) & (np.hypot(along, across) <= max_path_m) & (angle <= 5.0)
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
        key = (int(inliers.sum()), -float(np.average(angle[inliers] ** 2, weights=weights[inliers])))
        if best_key is None or key > best_key:
            best_key, best_point, best_inliers = key, point, inliers

    if best_point is None:
        return None, []

    for _ in range(3):
        distance = np.linalg.norm(stations[best_inliers] - best_point, axis=1)
        angular_weights = weights[best_inliers] / np.maximum(30.0, distance) ** 2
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


def fuse_ai_seld_network(
    origins: dict[str, np.ndarray],
    node_predictions: dict[str, dict | None],
    node_rms: dict[str, float],
    max_path_m: float,
    ground_z_m: float,
) -> dict:
    """Central 7-node Multi-ACCDOA fusion: content-based clutter gate + RANSAC/WLS 3D localization."""
    active_labels = [k for k, v in node_predictions.items() if v is not None]
    if not active_labels:
        return {
            "predicted_class": "Quadcopter_Small",
            "class_confidence": 0.0,
            "is_clutter": False,
            "class_norms": [0.0, 0.0, 0.0, 0.0],
            "clutter_nodes": [],
            "valid_aircraft_nodes": [],
            "bearings": {k: None for k in origins},
            "fix_m": None,
            "inliers": [],
        }

    max_rms = max(float(node_rms.get(k, 1e-6)) for k in active_labels)
    snr_weights = {
        k: float(np.clip(node_rms.get(k, 1e-6) / max(max_rms, 1e-9), 0.22, 1.0)) for k in active_labels
    }
    w_sum = sum(snr_weights.values())

    weighted_scores = {c: 0.0 for c in CLASS_NAMES}
    clutter_nodes: list[str] = []
    aircraft_nodes: list[str] = []

    for label in active_labels:
        pred = node_predictions[label]
        assert pred is not None
        w = snr_weights[label]
        scores = pred["class_scores"]
        for c in CLASS_NAMES:
            weighted_scores[c] += w * float(scores.get(c, 0.0))
        if pred["is_clutter"] and float(scores.get(CLUTTER_CLASS, 0.0)) >= 0.32:
            clutter_nodes.append(label)
        elif float(pred.get("aircraft_confidence", 0.0)) >= 0.25:
            aircraft_nodes.append(label)

    for c in CLASS_NAMES:
        weighted_scores[c] /= max(w_sum, 1e-6)

    best_aircraft = max(AIRCRAFT_CLASSES, key=lambda c: weighted_scores[c])
    best_aircraft_score = weighted_scores[best_aircraft]
    clutter_score = weighted_scores[CLUTTER_CLASS]

    # Majority / weighted-activity content gate: reject false alarm if Ambient_Clutter dominates
    majority_clutter = (
        len(clutter_nodes) >= 4
        or (len(clutter_nodes) > len(aircraft_nodes) and clutter_score >= 0.35)
        or (clutter_score > best_aircraft_score * 1.05 and clutter_score >= 0.38)
    )

    formatted_bearings: dict[str, dict | None] = {}
    if majority_clutter:
        clutter_confs = sorted(
            [float(node_predictions[k]["class_scores"][CLUTTER_CLASS]) for k in active_labels if node_predictions[k] is not None],
            reverse=True,
        )
        top_k = clutter_confs[: min(4, len(clutter_confs))]
        conf = float(np.clip(np.mean(top_k) if top_k else clutter_score, 0.0, 1.0))
        for label in origins:
            pred = node_predictions.get(label)
            if pred is None:
                formatted_bearings[label] = None
            else:
                az, el = pred["class_doa_deg"][CLUTTER_CLASS]
                formatted_bearings[label] = {
                    "azimuth_deg": round(float(az), 3),
                    "elevation_deg": round(float(el), 3),
                    "confidence": round(float(pred["class_scores"][CLUTTER_CLASS]), 4),
                    "predicted_class": pred["predicted_class"],
                    "is_clutter": bool(pred["is_clutter"]),
                }
        return {
            "predicted_class": CLUTTER_CLASS,
            "class_confidence": round(conf, 4),
            "is_clutter": True,
            "class_norms": [round(float(np.clip(weighted_scores[c], 0.0, 1.0)), 4) for c in CLASS_NAMES],
            "clutter_nodes": clutter_nodes,
            "valid_aircraft_nodes": [],
            "bearings": formatted_bearings,
            "fix_m": None,
            "inliers": [],
        }

    # Aircraft consensus: collect DOA rays ONLY from valid aircraft-identifying nodes
    valid_bearings_for_fix: dict[str, dict | None] = {}
    air_confs: list[float] = []
    valid_aircraft_nodes: list[str] = []

    for label in origins:
        pred = node_predictions.get(label)
        if pred is None:
            formatted_bearings[label] = None
            valid_bearings_for_fix[label] = None
            continue

        c_score = float(pred["class_scores"][best_aircraft])
        node_is_valid_aircraft = (not pred["is_clutter"]) and (c_score >= 0.22 or pred["aircraft_confidence"] >= 0.30)
        az, el = pred["class_doa_deg"][best_aircraft]
        entry = {
            "azimuth_deg": round(float(az), 3),
            "elevation_deg": round(float(el), 3),
            "confidence": round(float(max(c_score, pred["aircraft_confidence"] * 0.85)), 4),
            "predicted_class": pred["predicted_class"],
            "is_clutter": bool(pred["is_clutter"]),
        }
        formatted_bearings[label] = entry
        if node_is_valid_aircraft:
            valid_bearings_for_fix[label] = entry
            valid_aircraft_nodes.append(label)
            air_confs.append(c_score)
        else:
            valid_bearings_for_fix[label] = None

    air_confs.sort(reverse=True)
    top_air = air_confs[: min(4, len(air_confs))]
    net_conf = float(np.clip(np.mean(top_air) if top_air else best_aircraft_score, 0.0, 1.0))

    fix_m, inliers = robust_fix(origins, valid_bearings_for_fix, max_path_m, ground_z_m)
    return {
        "predicted_class": best_aircraft,
        "class_confidence": round(net_conf, 4),
        "is_clutter": False,
        "class_norms": [round(float(np.clip(weighted_scores[c], 0.0, 1.0)), 4) for c in CLASS_NAMES],
        "clutter_nodes": clutter_nodes,
        "valid_aircraft_nodes": valid_aircraft_nodes,
        "bearings": formatted_bearings,
        "fix_m": fix_m,
        "inliers": inliers,
    }
