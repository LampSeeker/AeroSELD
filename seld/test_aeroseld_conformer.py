"""Unit tests for 4-class acoustic signatures, Conformer + Multi-ACCDOA, 7-node clutter gate, and 5 Hz XAI telemetry."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
import unittest
from uuid import uuid4

import numpy as np
import torch

SELD_DIR = Path(__file__).resolve().parent
BRIDGE_DIR = SELD_DIR.parent / "_orca_workspace" / "04_sim_bridge"
for p in (str(SELD_DIR), str(BRIDGE_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

from acoustic_signatures import CLASS_NAMES, DEFAULT_WAV_DIR, ContinuousSignatureGenerator
from aeroseld_conformer import (
    CUBE_MICS_M,
    DEFAULT_CHECKPOINT,
    WINDOW_SAMPLES,
    _propagate_cube_batch,
    infer_multi_accdoa,
    load_pretrained_conformer,
    synthesize_class_batch,
)
from fob_doa import MAX_PACKET_BYTES, NETWORK_NAMES, Benchmark, extract_oscilloscope_trace, extract_spectrum_24
from fob_fusion import fuse_ai_seld_network


class TestAeroSeldConformer(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.model = load_pretrained_conformer(DEFAULT_CHECKPOINT, device="cpu")
        cls.mics = torch.from_numpy(CUBE_MICS_M)

    def test_streaming_signatures_finite_and_distinct(self) -> None:
        gen = ContinuousSignatureGenerator(seed=7)
        for cls_name in CLASS_NAMES:
            gen.reset(cls_name)
            a = gen.next_chunk(3200, cls_name, radial_speed_mps=22.0)
            b = gen.next_chunk(3200, cls_name, radial_speed_mps=22.0)
            self.assertEqual(a.shape, (3200,))
            self.assertTrue(np.isfinite(a).all() and np.isfinite(b).all())
            self.assertGreater(float(np.std(a)), 0.1)

    def test_multi_accdoa_shape_and_norm_bounds(self) -> None:
        gen = torch.Generator().manual_seed(123)
        mono = synthesize_class_batch(0, gen, 2, WINDOW_SAMPLES + 2400, torch.device("cpu"))
        pos = torch.tensor([[120.0, 80.0, 45.0], [-90.0, 140.0, 30.0]])
        audio = _propagate_cube_batch(mono, pos, pos, torch.zeros(2), torch.full((2,), -8.3), self.mics)
        with torch.inference_mode():
            out = self.model(audio)
        self.assertEqual(tuple(out.shape), (2, 32, 2, 4, 3))
        norms = out.norm(dim=-1)
        self.assertTrue(bool((norms >= 0.0).all() and (norms <= 1.0001).all()))

    def test_7node_aircraft_triangulation_and_clutter_rejection(self) -> None:
        angles = np.linspace(0.0, 2.0 * np.pi, 6, endpoint=False)
        origins = {"C": np.array([0.0, 0.0, 8.3])}
        for i, ang in enumerate(angles, start=1):
            origins[f"N{i}"] = np.array([450.0 * np.cos(ang), 450.0 * np.sin(ang), 12.0])
        names = tuple(origins.keys())
        src = np.array([140.0, -110.0, 95.0], dtype=np.float32)
        rel = torch.from_numpy(np.stack([src - origins[k] for k in names], axis=0).astype(np.float32))
        gen = torch.Generator().manual_seed(99)

        # 1) Quadcopter_Small (+20 dB realistic sensor noise floor) -> classify & recover 3D position
        q_mono = synthesize_class_batch(0, gen, 1, WINDOW_SAMPLES + 2400, torch.device("cpu")).expand(7, -1)
        q_audio = _propagate_cube_batch(q_mono, rel, rel, torch.full((7,), 0.35), torch.full((7,), -8.3), self.mics)
        q_audio = q_audio + 0.05 * q_audio.std() * torch.randn(q_audio.shape, generator=gen)
        q_preds = dict(zip(names, infer_multi_accdoa(self.model, q_audio, device="cpu")))
        q_rms = {k: 1.0 for k in names}
        q_fused = fuse_ai_seld_network(origins, q_preds, q_rms, 3000.0, 0.0)
        self.assertFalse(q_fused["is_clutter"])
        self.assertEqual(q_fused["predicted_class"], "Quadcopter_Small")
        self.assertIsNotNone(q_fused["fix_m"])
        self.assertLess(float(np.linalg.norm(q_fused["fix_m"] - src)), 45.0)

        # 2) Ambient_Clutter from exact same 3D coordinate -> must reject false alarm (fix_m is None)
        c_mono = synthesize_class_batch(3, gen, 1, WINDOW_SAMPLES + 2400, torch.device("cpu")).expand(7, -1)
        c_audio = _propagate_cube_batch(c_mono, rel, rel, torch.full((7,), 0.35), torch.full((7,), -8.3), self.mics)
        c_audio = c_audio + 0.05 * c_audio.std() * torch.randn(c_audio.shape, generator=gen)
        c_preds = dict(zip(names, infer_multi_accdoa(self.model, c_audio, device="cpu")))
        c_fused = fuse_ai_seld_network(origins, c_preds, q_rms, 3000.0, 0.0)
        self.assertTrue(c_fused["is_clutter"])
        self.assertEqual(c_fused["predicted_class"], "Ambient_Clutter")
        self.assertIsNone(c_fused["fix_m"])
        self.assertEqual(len(c_fused["class_norms"]), 4)

        w64 = extract_oscilloscope_trace(c_audio[0, 0].numpy(), n_points=64)
        s24 = extract_spectrum_24(c_audio[0].numpy())
        self.assertEqual(len(w64), 64)
        self.assertEqual(len(s24), 24)
        self.assertTrue(all(-100 <= v <= 100 for v in w64))
        self.assertTrue(all(0 <= v <= 100 for v in s24))

    def test_fob_5hz_xai_packet_and_wav_revision(self) -> None:
        args = argparse.Namespace(
            device="cpu",
            checkpoint=DEFAULT_CHECKPOINT,
            recording=None,
            sensor=None,
            reflection_gain=0.45,
            default_class="Quadcopter_Small",
            audio_source="hybrid",
            wav_dir=DEFAULT_WAV_DIR,
        )
        bench = Benchmark(args)
        session = str(uuid4())
        network_cm = {"C": [0.0, 0.0, 830.0]}
        for i, ang in enumerate(np.linspace(0.0, 2.0 * np.pi, 6, endpoint=False), start=1):
            network_cm[f"N{i}"] = [float(45000.0 * np.cos(ang)), float(45000.0 * np.sin(ang)), 1200.0]

        replies = []
        for seq in range(6):
            scene = {
                "v": 2,
                "type": "scene",
                "session": session,
                "seq": seq,
                "flight_epoch": 0,
                "source_class": "Quadcopter_Small",
                "audio_preset": "drone_small_249g",
                "audio_source": "synthetic",
                "audio_revision": 2,
                "ground_z_cm": 0,
                "source_cm": [12000.0, -9000.0, 8500.0],
                "sensors_cm": {
                    "West": [-3000.0, 0.0, 830.0],
                    "North": [0.0, -3000.0, 830.0],
                    "East": [3000.0, 0.0, 830.0],
                },
                "network_cm": network_cm,
            }
            replies.append(bench.frame(scene, reset=(seq == 0), new_session=(seq == 0)))

        # Warmup requires 4 chunks (seq 0..2 return None), then unthrottled 5 Hz replies on seq 3, 4, 5
        self.assertEqual([r is not None for r in replies], [False, False, False, True, True, True])
        last = replies[-1]
        assert last is not None
        self.assertEqual(last["audio_revision"], 2)
        self.assertEqual(last["audio_source"], "SYNTH")
        self.assertIn(last["rep_node"], NETWORK_NAMES)
        self.assertEqual(len(last["waveform_64"]), 64)
        self.assertEqual(len(last["spectrum_24"]), 24)
        self.assertEqual(len(last["class_norms"]), 4)
        self.assertEqual(len(last["node_votes"]), 7)
        self.assertTrue(all(len(v["wave_32"]) == 32 for v in last["node_votes"]))
        raw = json.dumps(last, allow_nan=False, separators=(",", ":")).encode("utf-8")
        self.assertLess(len(raw), MAX_PACKET_BYTES)


if __name__ == "__main__":
    unittest.main()
