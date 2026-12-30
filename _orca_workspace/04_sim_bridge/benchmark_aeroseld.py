"""Reproducible end-to-end benchmark for AeroSELD Conformer + Multi-ACCDOA & 7-node 3D fusion."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from statistics import median
import sys
import time
import uuid

import numpy as np
import torch

BRIDGE_DIR = Path(__file__).resolve().parent
REPO_ROOT = BRIDGE_DIR.parents[1]
SELD_DIR = REPO_ROOT / "seld"
for p in (str(BRIDGE_DIR), str(SELD_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

from acoustic_signatures import CLASS_NAMES, DEFAULT_WAV_DIR, HUD_SHORT_LABELS, WAV_HOLDOUT, load_wav_pool
from aeroseld_conformer import (
    CUBE_MICS_M,
    DEFAULT_CHECKPOINT,
    WINDOW_SAMPLES,
    _propagate_cube_batch,
    infer_multi_accdoa,
    load_pretrained_conformer,
    synthesize_class_batch,
)
from fob_doa import Benchmark, NETWORK_NAMES
from fob_fusion import fuse_ai_seld_network


BANDS = ((800.0, 1500.0), (300.0, 800.0), (100.0, 300.0), (0.0, 100.0))


def _load_plan() -> tuple[dict[str, list[float]], np.ndarray]:
    plan_path = BRIDGE_DIR / "network_plan.json"
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    nodes_cm = {
        k: [v[0] * 100.0, v[1] * 100.0, (v[2] + 8.3) * 100.0] for k, v in plan["nodes_m"].items()
    }
    # Match UE5 flight profile heights from AcousticBenchmark.cpp LoadNetworkPlan()
    route_cm = np.array(plan["route_m"], dtype=np.float64) * 100.0
    for i in range(len(route_cm)):
        if 60 <= i <= 110:
            route_cm[i, 2] += 4500.0
    for i in range(60):
        route_cm[i, 2] = 22000.0 + (route_cm[60, 2] - 22000.0) * (i / 60.0)
    for i in range(111, len(route_cm)):
        route_cm[i, 2] = route_cm[110, 2] + (2500.0 - route_cm[110, 2]) * ((i - 110) / 30.0)
    return nodes_cm, route_cm


def _route_timeline(route_cm: np.ndarray) -> np.ndarray:
    times = [0.0]
    for i in range(1, len(route_cm)):
        speed_cm_s = 2800.0 if i <= 60 else 3000.0
        dist = float(np.linalg.norm(route_cm[i] - route_cm[i - 1]))
        times.append(times[-1] + dist / speed_cm_s)
    return np.array(times, dtype=np.float64)


def _interp_route(route_cm: np.ndarray, times: np.ndarray, t: float) -> np.ndarray:
    t = float(np.clip(t, 0.0, times[-1]))
    seg = int(np.clip(np.searchsorted(times, t, side="right") - 1, 0, len(times) - 2))
    span = max(times[seg + 1] - times[seg], 1e-6)
    alpha = (t - times[seg]) / span
    return route_cm[seg] + alpha * (route_cm[seg + 1] - route_cm[seg])


def run_flight_benchmark(device_name: str, checkpoint=DEFAULT_CHECKPOINT, *,
                         audio_source="synthetic", wav_dir=DEFAULT_WAV_DIR, cases=None) -> dict:
    nodes_cm, route_cm = _load_plan()
    times = _route_timeline(route_cm)
    duration = float(times[-1])

    # Existing 3-tower courtyard baseline coordinates (cm) from L_MountainFOB
    sensors_cm = {
        "West": [-4300.0, -800.0, 1150.0],
        "North": [400.0, -4400.0, 1150.0],
        "East": [4500.0, 600.0, 1150.0],
    }

    ns = argparse.Namespace(
        checkpoint=checkpoint,
        audio_source=audio_source,
        wav_dir=wav_dir,
        device=device_name,
        reflection_gain=0.45,
        default_class="Quadcopter_Small",
        recording=None,
        sensor=None,
    )
    bench = Benchmark(ns)

    flight_results: dict[str, dict] = {}
    if cases is None:
        cases = [(name, "") for name in CLASS_NAMES]
    for cls_idx, (cls_name, preset) in enumerate(cases):
        bench.rng = np.random.default_rng(42)
        bench.sig_gen = type(bench.sig_gen)(seed=42)
        session = str(uuid.uuid4())
        total_steps = int(duration / 0.2)
        correct_cls = 0
        total_replies = 0
        clutter_flags = 0
        false_3d_fixes = 0
        confs: list[float] = []
        band_errors: dict[str, list[tuple[float | None, float | None]]] = {
            f"{int(min(1400, hi))}-{int(lo)}m": [] for lo, hi in BANDS
        }

        for seq in range(total_steps):
            t_s = seq * 0.2
            src_cm = _interp_route(route_cm, times, t_s)
            scene = {
                "v": 2,
                "type": "scene",
                "session": session,
                "seq": seq,
                "flight_epoch": cls_idx + 1,
                "source_class": cls_name,
                "audio_preset": preset,
                "ground_z_cm": 0.0,
                "source_cm": src_cm.tolist(),
                "sensors_cm": sensors_cm,
                "network_cm": nodes_cm,
            }
            reply = bench.frame(scene, reset=(seq == 0), new_session=(seq == 0))
            if reply is None:
                continue

            assert reply["audio_source"] == ("REAL-WAV" if audio_source == "wav" else "SYNTH")
            # Verify required UDP v2 AI fields exist
            assert {"predicted_class", "class_confidence", "is_clutter"} <= reply.keys()
            total_replies += 1
            pred_cls = reply["predicted_class"]
            is_clut = bool(reply["is_clutter"])
            confs.append(float(reply["class_confidence"]))
            if pred_cls == cls_name:
                correct_cls += 1
            if is_clut:
                clutter_flags += 1

            net = reply["network"]
            fix_cm = net["fix_cm"]
            base_cm = net["baseline_fix_cm"]
            if cls_name == "Ambient_Clutter":
                if fix_cm is not None:
                    false_3d_fixes += 1
                continue

            dist_m = float(np.hypot(src_cm[0], src_cm[1]) / 100.0)
            err7 = float(np.linalg.norm(np.array(fix_cm) - src_cm) / 100.0) if fix_cm is not None else None
            err3 = float(np.linalg.norm(np.array(base_cm) - src_cm) / 100.0) if base_cm is not None else None
            for lo, hi in BANDS:
                if lo <= dist_m < hi:
                    band_errors[f"{int(min(1400, hi))}-{int(lo)}m"].append((err7, err3))
                    break

        band_summary = {}
        all_err7 = []
        all_err3 = []
        for band_key, pairs in band_errors.items():
            e7 = [a for a, _ in pairs if a is not None]
            e3 = [b for _, b in pairs if b is not None]
            all_err7.extend(e7)
            all_err3.extend(e3)
            band_summary[band_key] = {
                "frames": len(pairs),
                "fix7_count": len(e7),
                "fix7_median_m": round(float(median(e7)), 2) if e7 else None,
                "fix3_count": len(e3),
                "fix3_median_m": round(float(median(e3)), 2) if e3 else None,
            }

        flight_results[preset or cls_name] = {
            "class": cls_name,
            "hud_label": HUD_SHORT_LABELS[cls_name],
            "frames_evaluated": total_replies,
            "network_class_accuracy_pct": round(100.0 * correct_cls / max(total_replies, 1), 2),
            "mean_confidence_pct": round(100.0 * float(np.mean(confs)), 2),
            "clutter_rejected_pct": round(100.0 * clutter_flags / max(total_replies, 1), 2),
            "false_3d_fixes": false_3d_fixes,
            "total_fix7_count": len(all_err7),
            "overall_fix7_median_m": round(float(median(all_err7)), 2) if all_err7 else None,
            "total_fix3_count": len(all_err3),
            "overall_fix3_median_m": round(float(median(all_err3)), 2) if all_err3 else None,
            "bands": band_summary,
        }
    return flight_results


def run_snr_stress_benchmark(device_name: str, trials_per_class: int = 40, checkpoint=DEFAULT_CHECKPOINT) -> dict:
    """Evaluate 7-node network classification, clutter rejection & single-node DOA across SNR -15..+20 dB."""
    device = torch.device(device_name if device_name != "auto" else ("cuda" if torch.cuda.is_available() else "cpu"))
    model = load_pretrained_conformer(checkpoint, device=device)
    mics_gpu = torch.from_numpy(CUBE_MICS_M).to(device)
    nodes_cm, _ = _load_plan()
    origins_m = {k: np.array([v[0] * 0.01, -v[1] * 0.01, v[2] * 0.01]) for k, v in nodes_cm.items()}

    gen = torch.Generator(device=device).manual_seed(9001)
    snr_levels = [20, 10, 5, 0, -5, -10, -15]
    snr_report: dict[str, dict] = {}
    pad = 2400
    total_len = WINDOW_SAMPLES + pad

    for snr_db in snr_levels:
        net_correct = 0
        net_total = 0
        clutter_blocked = 0
        clutter_total = 0
        air_false_reject = 0
        air_total = 0
        node_doa_errs: list[float] = []

        for c_idx, c_name in enumerate(CLASS_NAMES):
            mono_all = synthesize_class_batch(c_idx, gen, trials_per_class, total_len, device)
            for t_i in range(trials_per_class):
                # Random 3D source inside 1.1 km around FOB
                az_s = float(torch.rand(1, generator=gen, device=device).item() * 2.0 * np.pi)
                dist_xy = float(80.0 + 920.0 * torch.rand(1, generator=gen, device=device).item())
                alt_z = float(35.0 + 185.0 * torch.rand(1, generator=gen, device=device).item())
                src_m = np.array([dist_xy * np.cos(az_s), dist_xy * np.sin(az_s), alt_z], dtype=np.float32)

                rel_pos = np.stack([src_m - origins_m[k] for k in NETWORK_NAMES], axis=0).astype(np.float32)  # (7, 3)
                pos_t = torch.from_numpy(rel_pos).to(device)
                mono_7 = mono_all[t_i : t_i + 1].expand(7, -1)
                refl_g = torch.full((7,), 0.45, device=device)
                ground_z = torch.from_numpy(-np.array([origins_m[k][2] for k in NETWORK_NAMES], dtype=np.float32)).to(device)

                clean_7 = _propagate_cube_batch(mono_7, pos_t, pos_t, refl_g, ground_z, mics_gpu)
                sig_rms = clean_7.square().mean(dim=(1, 2), keepdim=True).clamp(min=1e-12).sqrt()
                noise = torch.randn_like(clean_7)
                noise = noise / noise.square().mean(dim=(1, 2), keepdim=True).clamp(min=1e-12).sqrt()
                noisy_7 = clean_7 + sig_rms * (10.0 ** (-snr_db / 20.0)) * noise

                preds = infer_multi_accdoa(model, noisy_7, device=device)
                rms_dict = {k: float(sig_rms[i].item()) for i, k in enumerate(NETWORK_NAMES)}
                pred_dict = dict(zip(NETWORK_NAMES, preds))
                fused = fuse_ai_seld_network(origins_m, pred_dict, rms_dict, 3000.0, 0.0)

                net_total += 1
                if fused["predicted_class"] == c_name:
                    net_correct += 1
                if c_name == "Ambient_Clutter":
                    clutter_total += 1
                    if fused["is_clutter"] and fused["fix_m"] is None:
                        clutter_blocked += 1
                else:
                    air_total += 1
                    if fused["is_clutter"]:
                        air_false_reject += 1
                    for i, k in enumerate(NETWORK_NAMES):
                        u_true = rel_pos[i] / np.linalg.norm(rel_pos[i])
                        az_p, el_p = preds[i]["class_doa_deg"][c_name]
                        az_r, el_r = np.radians(az_p), np.radians(el_p)
                        u_pred = np.array([np.cos(el_r) * np.cos(az_r), np.cos(el_r) * np.sin(az_r), np.sin(el_r)])
                        node_doa_errs.append(float(np.degrees(np.arccos(np.clip(np.dot(u_true, u_pred), -1.0, 1.0)))))

        snr_report[f"{snr_db:+d}dB"] = {
            "network_7node_acc_pct": round(100.0 * net_correct / net_total, 2),
            "clutter_rejection_pct": round(100.0 * clutter_blocked / max(clutter_total, 1), 2),
            "aircraft_false_reject_pct": round(100.0 * air_false_reject / max(air_total, 1), 2),
            "node_doa_median_deg": round(float(np.median(node_doa_errs)), 2),
            "node_doa_p90_deg": round(float(np.percentile(node_doa_errs, 90)), 2),
        }
    return snr_report


def measure_inference_latency(runs: int = 15, checkpoint=DEFAULT_CHECKPOINT) -> dict:
    """Measure end-to-end 10-array (7 network + 3 baseline) batched forward latency on CPU and CUDA."""
    latencies: dict[str, dict] = {}
    targets = ["cpu"] + (["cuda"] if torch.cuda.is_available() else [])
    rng = np.random.default_rng(7)
    dummy = rng.standard_normal((10, 8, WINDOW_SAMPLES)).astype(np.float32)

    for dev_str in targets:
        dev = torch.device(dev_str)
        model = load_pretrained_conformer(checkpoint, device=dev)
        # 3 warmup runs
        for _ in range(3):
            res = infer_multi_accdoa(model, dummy, device=dev)
            assert len(res) == 10
        if dev.type == "cuda":
            torch.cuda.synchronize()
        times_ms: list[float] = []
        for _ in range(runs):
            t0 = time.perf_counter()
            res = infer_multi_accdoa(model, dummy, device=dev)
            if dev.type == "cuda":
                torch.cuda.synchronize()
            dt_ms = (time.perf_counter() - t0) * 1000.0
            assert len(res) == 10 and "predicted_class" in res[0]
            times_ms.append(dt_ms)
        latencies[dev_str] = {
            "runs": runs,
            "batch_arrays": 10,
            "median_ms": round(float(np.median(times_ms)), 2),
            "min_ms": round(float(np.min(times_ms)), 2),
            "max_ms": round(float(np.max(times_ms)), 2),
        }
    return latencies


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--device", default="auto", choices=("auto", "cpu", "cuda"))
    parser.add_argument("--out-json", type=Path, default=REPO_ROOT / "seld/weights/benchmark_results.json")
    parser.add_argument("--compare-audio", action="store_true", help="Compare paired flights using held-out WAVs")
    parser.add_argument("--wav-dir", type=Path, default=DEFAULT_WAV_DIR)
    parser.add_argument("--checkpoint", type=Path, default=DEFAULT_CHECKPOINT)
    args = parser.parse_args()
    if args.compare_audio:
        pool = load_wav_pool(args.wav_dir)
        cases = [(name, stem) for name, clips in pool.items() for stem in clips if stem in WAV_HOLDOUT]
        if {stem for _, stem in cases} != WAV_HOLDOUT:
            parser.error("--compare-audio requires all three held-out recordings")
        payload = {
            "SYNTHETIC": run_flight_benchmark(args.device, args.checkpoint),
            "REAL-WAV": run_flight_benchmark(args.device, args.checkpoint, audio_source="wav",
                                            wav_dir=args.wav_dir, cases=cases),
        }
        args.out_json.parent.mkdir(parents=True, exist_ok=True)
        args.out_json.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        print("Saved audio comparison:", args.out_json)
        return

    print("1/3 Measuring 10-array batched Conformer+Multi-ACCDOA inference latency...")
    latency = measure_inference_latency(runs=15, checkpoint=args.checkpoint)
    print("    Latency:", latency)

    print("2/3 Running 1.4 km 3D mountain approach benchmark across all 4 acoustic signatures...")
    flight = run_flight_benchmark(args.device, args.checkpoint)
    for k, v in flight.items():
        print(
            f"    {k:17s} | acc={v['network_class_accuracy_pct']:6.2f}% | conf={v['mean_confidence_pct']:5.1f}% | "
            f"clutter_rej={v['clutter_rejected_pct']:6.2f}% | 7N_fixes={v['total_fix7_count']} (med={v['overall_fix7_median_m']}m) | "
            f"3N_fixes={v['total_fix3_count']} (med={v['overall_fix3_median_m']}m)"
        )

    print("3/3 Running stratified 7-node multi-SNR stress test (-15 dB .. +20 dB)...")
    snr = run_snr_stress_benchmark(args.device, trials_per_class=35, checkpoint=args.checkpoint)
    for k, v in snr.items():
        print(f"    SNR {k:6s} | 7N_acc={v['network_7node_acc_pct']:6.2f}% | clutter_rej={v['clutter_rejection_pct']:6.2f}% | DOA_med={v['node_doa_median_deg']:5.2f} deg")

    payload = {
        "model": "AeroSeldConformer_MultiACCDOA_v1",
        "parameters": 555120,
        "window_seconds": WINDOW_SAMPLES / 16000.0,
        "reflection_gain": 0.45,
        "latency_10_arrays": latency,
        "mountain_1400m_flight": flight,
        "snr_stress_7node": snr,
    }
    args.out_json.parent.mkdir(parents=True, exist_ok=True)
    args.out_json.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print("Saved full benchmark JSON:", args.out_json)


if __name__ == "__main__":
    main()
