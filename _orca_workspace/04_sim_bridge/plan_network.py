"""Plan the distributed FOB microphone network from the exported bare-earth grid."""
import argparse
import json
from pathlib import Path

import numpy as np


def plan(path):
    grid = json.loads(path.read_text(encoding="utf-8-sig"))
    heights = np.asarray(grid["ground_z"], dtype=float)
    step = grid["step_m"]
    lower = np.array([grid["x_min"], grid["y_min"]])
    if grid["unit"] != "m" or heights.shape != (grid["rows"], grid["columns"]):
        raise ValueError("Expected the FOB meter height grid")

    def ground(xy):
        index = (np.asarray(xy) - lower) / step
        if np.any(index < 0) or np.any(index > np.array(heights.shape[::-1]) - 1):
            raise ValueError("Position outside the terrain grid")
        x, y = np.minimum(index.astype(int), np.array(heights.shape[::-1]) - 2).T
        u, v = index.T - np.array([x, y])
        return ((1-v) * ((1-u)*heights[y,x] + u*heights[y,x+1]) +
                v * ((1-u)*heights[y+1,x] + u*heights[y+1,x+1]))

    heading = np.radians(53)
    northeast = np.array([np.cos(heading), -np.sin(heading)])
    ranges = np.arange(1400, -1, -10)
    course = ranges[:, None] * northeast
    surface = ground(course)
    descent = np.interp(ranges, [0, 300, 800, 1400], [25, surface[110]+45, surface[60]+45, 220])
    valley = (ranges <= 800) & (ranges >= 300)
    descent[valley] = surface[valley] + 45
    route = np.column_stack((course, descent))
    clearance = float(np.min(descent - surface))
    if clearance < 20:
        raise ValueError(f"Route clearance {clearance:.1f} m is less than 20 m")

    phi = np.arange(0, 2*np.pi, np.pi/4)
    horizontal = np.concatenate([r*np.stack((np.cos(phi), np.sin(phi)), axis=1) for r in (200, 500, 900, 1300)])
    targets = np.vstack((route[::10], np.column_stack((horizontal, ground(horizontal)+100))))
    candidates = [[0., 0.]]
    sectors = []
    for sector in range(6):
        az = np.radians(sector*60 + np.arange(-25, 26, 10))
        direction = np.stack((np.cos(az), np.sin(az)), axis=1)
        xy = np.concatenate([r*direction for r in range(400, 651, 25)])
        local = ground((xy[:,None] + np.array([[10,0],[-10,0],[0,10],[0,-10]])).reshape(-1,2)).reshape(-1,4)
        grade = np.hypot(local[:,0] - local[:,1], local[:,2] - local[:,3]) / 20
        sectors.append(np.arange(len(candidates), len(candidates) + int((grade <= .35).sum())))
        candidates.extend(xy[grade <= .35].tolist())
    seats = np.array(candidates)
    z = ground(seats)
    origins = np.column_stack((seats, z+8.3))
    rays = targets[None] - origins[:,None]
    distance = np.linalg.norm(rays, axis=2)
    directions = rays / distance[...,None]
    t = np.linspace(.03, .97, 80)
    sight = origins[:,None,None] + rays[:,:,None] * t[None,None,:,None]
    margins = (sight[...,2] - ground(sight[...,:2].reshape(-1,2)).reshape(sight.shape[:-1])).min(axis=2)
    visible = margins >= 3
    nearby = seats[:,None] + 35*np.stack((np.cos(phi), np.sin(phi)), axis=1)
    cliff = np.max(np.abs(ground(nearby.reshape(-1,2)).reshape(-1,8)-z[:,None]), axis=1)
    fisher = (np.eye(3) - directions[...,None]*directions[...,None,:]) * (
        np.where(visible, 1., .07) / (distance / 500)**2)[...,None,None]

    def score(indices):
        information = np.sum(fisher[indices], axis=0)
        gdop = np.sqrt(np.sum(1/np.maximum(np.linalg.eigvalsh(information), 1e-8), axis=1))
        return float(.65 * gdop.mean() + .35 * np.percentile(gdop, 90)
                     + .8 * (1-visible[indices].mean()) + .025 * cliff[indices].mean())

    selected = [0] + [min(group, key=lambda i: -visible[i].mean() + .02*cliff[i]) for group in sectors]
    initial = score(selected)
    for _ in range(5):
        for slot, group in enumerate(sectors, 1):
            selected[slot] = min(group, key=lambda i: score(selected[:slot] + [i] + selected[slot+1:]))
    nodes = np.column_stack((seats[selected], z[selected]))
    ids = ["C"] + [f"N{i}" for i in range(1,7)]
    return {"nodes_m": dict(zip(ids, nodes.round(3).tolist())), "route_m": route.round(3).tolist(),
            "candidate_count": len(seats), "objective_initial": round(initial, 4),
            "objective_final": round(score(selected), 4),
            "visible_ray_fraction": round(float(visible[selected].mean()), 4),
            "grid_min_clearance_m": round(clearance, 2)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("terrain", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    result = plan(args.terrain)
    args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print({key: value for key, value in result.items() if key != "route_m"})
