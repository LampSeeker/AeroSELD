"""FOB v2: 7-node distributed AeroSELD Conformer + Multi-ACCDOA server with content-based clutter gate."""

from __future__ import annotations

import argparse
from itertools import product
import json
import logging
from pathlib import Path
import socket
import sys
import time
from uuid import UUID

import numpy as np
import torch

ROOT = Path(__file__).resolve().parents[2] / "seld"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from acoustic_signatures import (
    AUDIO_SOURCES, CLASS_NAMES, DEFAULT_WAV_DIR, ContinuousSignatureGenerator,
    load_wav_pool, select_wav, wav_samples,
)
from aeroseld_conformer import (
    CUBE_MICS_M,
    DEFAULT_CHECKPOINT,
    WINDOW_SAMPLES,
    infer_multi_accdoa,
    load_pretrained_conformer,
)
from doa import C, SR
from fob_fusion import baseline_fix, fuse_ai_seld_network

NAMES = ("West", "North", "East")
NETWORK_NAMES = ("C", "N1", "N2", "N3", "N4", "N5", "N6")
CHUNK = SR // 5
FLIP = np.array([0.01, -0.01, 0.01])
MAX_PATH_M = 3000.0
MAX_PACKET_BYTES = 4096
HISTORY = int(MAX_PATH_M * SR / C) + CHUNK + 2
HISTORY_AXIS = np.arange(HISTORY + CHUNK)
# Subtle sensor/ambient noise floor so SNR scales realistically with 30 m..1,400 m range
SENSOR_NOISE_STD = 8.5e-5


def coordinates(value, shape):
    result = np.asarray(value, dtype=float)
    if result.shape != shape or not np.all(np.isfinite(result)) or np.any(abs(result) > 1e9):
        raise ValueError(f"expected finite coordinates of shape {shape}")
    return result


class Benchmark:
    def __init__(self, args):
        self.device = torch.device(
            args.device if args.device != "auto" else ("cuda" if torch.cuda.is_available() else "cpu")
        )
        if self.device.type == "cpu":
            torch.set_num_threads(min(6, max(1, torch.get_num_threads())))
        self.model = load_pretrained_conformer(args.checkpoint, device=self.device)
        self.virtual_mics = CUBE_MICS_M.astype(np.float64)
        self.mics = np.broadcast_to(self.virtual_mics, (3, 8, 3))
        self.recording = None
        self.recording_sensor = None
        if args.recording:
            with np.load(args.recording, allow_pickle=False) as data:
                self.recording = np.asarray(data["audio"], dtype=np.float32)
                if data["sample_rate_hz"].item() != SR or not np.isfinite(self.recording).all():
                    raise ValueError("recording requires finite 16 kHz audio")
                if self.recording.ndim == 2 and self.recording.shape[0] == 8 and args.sensor:
                    self.recording_sensor = NAMES.index(args.sensor)
                    self.mics = self.mics.copy()
                    self.mics[self.recording_sensor] = coordinates(data["mics_m"], (8, 3))
                elif self.recording.ndim == 3 and self.recording.shape[:2] == (3, 8) and not args.sensor:
                    self.mics = coordinates(data["mics_m"], (3, 8, 3))
                else:
                    raise ValueError("use [3,8,samples], or [8,samples] with --sensor")

        self.gain = args.reflection_gain
        self.rng = np.random.default_rng(42)
        self.sig_gen = ContinuousSignatureGenerator(seed=42)
        self.source_class = args.default_class
        self.sig_gen.reset(self.source_class)
        self.audio_source = getattr(args, "audio_source", "hybrid")
        self.wav_pool = (load_wav_pool(getattr(args, "wav_dir", DEFAULT_WAV_DIR))
                         if self.recording is None else {})
        self.signature = None
        self.wav = None
        self.wav_name = ""
        self.wav_cursor = 0
        self.history = self.emit(HISTORY)
        self.window = np.zeros((3, 8, WINDOW_SAMPLES), dtype=np.float32)
        self.previous = None
        self.flight_epoch = 0
        self.samples = 0
        self.replay_start = 0

    def emit(self, count: int) -> np.ndarray:
        if self.wav is None:
            return self.sig_gen.next_chunk(count, self.source_class).astype(np.float64)
        wave = wav_samples(self.wav, self.wav_cursor, count)
        self.wav_cursor = (self.wav_cursor + count) % len(self.wav)
        return wave.astype(np.float64) * 3.3

    def synthesize(self, source: np.ndarray, origins: np.ndarray, ground_z: float) -> tuple[np.ndarray, np.ndarray]:
        microphones = origins[:, None, :] + self.virtual_mics
        image = source.copy()
        image[2] = 2.0 * ground_z - source[2]
        paths = np.linalg.norm(np.stack((source, image))[:, None, None, :] - microphones, axis=-1)
        if paths.max() > MAX_PATH_M:
            raise ValueError(f"propagation path exceeds {MAX_PATH_M} m")
        start = paths if self.previous is None else self.previous
        self.previous = paths

        offsets = np.arange(CHUNK)
        wave = self.emit(CHUNK)
        buffer = np.concatenate((self.history, wave))
        self.history = buffer[-HISTORY:]

        distance = start[..., None] + (paths - start)[..., None] * ((offsets + 1) / CHUNK)
        # The slope of the moving delay is the Doppler resampling rate.
        # Each mic uses its own fractional delay for TDOA, on both paths.
        signal = np.interp(HISTORY + offsets - distance * SR / C, HISTORY_AXIS, buffer)
        signal /= np.maximum(1.0, distance)

        gain = self.gain * (image[2] < ground_z) * (origins[:, 2] > ground_z)
        delay_ms = (paths[1] - paths[0]).mean(axis=1) * (1000.0 / C)
        out = signal[0] + gain[:, None, None] * signal[1]

        # Realistic subtle sensor/mountain background noise floor (and diffuse wind component on Ambient_Clutter)
        noise_std = SENSOR_NOISE_STD * (2.5 if self.source_class == "Ambient_Clutter" else 1.0)
        out = out + noise_std * self.rng.standard_normal(out.shape)
        return out.astype(np.float32), delay_ms

    @torch.inference_mode()
    def infer(self) -> tuple[list[dict | None], np.ndarray]:
        rms = np.sqrt(np.mean(self.window**2, axis=(1, 2)))
        active = np.flatnonzero(rms >= 1e-8)
        results: list[dict | None] = [None] * len(self.window)
        if len(active) == 0:
            return results, rms
        preds = infer_multi_accdoa(self.model, self.window[active], device=self.device)
        for idx, pred in zip(active.tolist(), preds):
            results[idx] = pred
        return results, rms

    def frame(self, scene: dict, reset: bool, new_session: bool) -> dict | None:
        req_class = scene.get("source_class", self.source_class)
        if not isinstance(req_class, str) or req_class not in CLASS_NAMES:
            req_class = "Quadcopter_Small"

        source = coordinates(scene["source_cm"], (3,)) * FLIP
        origins = coordinates([scene["sensors_cm"][key] for key in NAMES], (3, 3)) * FLIP
        ground = float(coordinates(scene["ground_z_cm"], ())) * 0.01
        network = self.recording is None and "network_cm" in scene
        if network:
            nodes = scene["network_cm"]
            if not isinstance(nodes, dict) or nodes.keys() != set(NETWORK_NAMES):
                raise ValueError(f"network_cm must contain exactly {', '.join(NETWORK_NAMES)}")
            extra = coordinates([nodes[key] for key in NETWORK_NAMES], (len(NETWORK_NAMES), 3)) * FLIP
            origins = np.concatenate((origins, extra))
        if len(origins) != len(self.window):
            self.window = np.zeros((len(origins), 8, WINDOW_SAMPLES), dtype=np.float32)
            reset = True

        epoch = scene.get("flight_epoch", 0)
        if type(epoch) is not int or not 0 <= epoch < 2**31:
            raise ValueError("flight_epoch must be a nonnegative int32")
        reset |= self.recording is None and epoch != self.flight_epoch
        preset = scene.get("audio_preset", "")
        override = scene.get("audio_source", "")
        revision = scene.get("audio_revision", 0)
        if (not isinstance(preset, str) or len(preset) > 128
                or override not in ("", "synthetic", "hybrid")
                or type(revision) is not int or not 0 <= revision < 2**31):
            raise ValueError("invalid audio preset, source, or revision")
        if self.recording is None:
            selection = (req_class, preset, override, revision)
            if selection != self.signature:
                self.wav = select_wav(self.wav_pool, req_class, preset, override or self.audio_source)
                self.wav_name = (preset or next(iter(self.wav_pool[req_class]))) if self.wav is not None else ""
                self.source_class = req_class
                self.signature = selection
                reset = True
        self.flight_epoch = epoch
        if reset:
            self.sig_gen.reset(self.source_class)
            self.wav_cursor = 0
            self.history = self.emit(HISTORY)
            self.window.fill(0.0)
            self.samples = 0
            self.previous = None

        seq = scene["seq"]
        if new_session:
            self.replay_start = seq
        delay = None
        if self.recording is None:
            audio, delay = self.synthesize(source, origins, ground)
            mode = "REFLECTION" if self.gain else "DIRECT"
        else:
            start = (seq - self.replay_start) * CHUNK
            audio = self.recording[..., start : start + CHUNK]
            if self.recording_sensor is not None:
                channels = np.zeros((3, 8, audio.shape[-1]), dtype=np.float32)
                channels[self.recording_sensor] = audio
                audio = channels
            mode = "RECORDED" if audio.shape[-1] == CHUNK else "REPLAY ENDED"

        raw_preds: list[dict | None] = [None] * len(origins)
        rms = np.zeros(len(origins), dtype=np.float32)
        if audio.shape[-1] == CHUNK:
            self.window[:, :, :-CHUNK] = self.window[:, :, CHUNK:]
            self.window[:, :, -CHUNK:] = audio
            self.samples += CHUNK
            # Infer once at least 0.8 s (4 chunks) has arrived; update at 1.67 Hz (every 3rd scene = 0.6 s)
            min_ready = min(WINDOW_SAMPLES, CHUNK * 4)
            if self.samples >= min_ready:
                if seq % 3 != 0 and self.samples > min_ready:
                    return None
                if self.samples < WINDOW_SAMPLES:
                    # Pad early warmup frames cleanly by tiling available recent audio
                    valid_audio = self.window[:, :, -self.samples :]
                    reps = int(np.ceil(WINDOW_SAMPLES / self.samples))
                    primed = np.tile(valid_audio, (1, 1, reps))[:, :, -WINDOW_SAMPLES:]
                    rms = np.sqrt(np.mean(primed**2, axis=(1, 2)))
                    preds = infer_multi_accdoa(self.model, primed, device=self.device)
                    raw_preds = list(preds)
                else:
                    raw_preds, rms = self.infer()
            else:
                return None

        # Format 3-node baseline bearings & classification summary
        base_preds = dict(zip(NAMES, raw_preds[: len(NAMES)]))
        base_rms = dict(zip(NAMES, rms[: len(NAMES)].tolist()))
        base_fusion = fuse_ai_seld_network(
            dict(zip(NAMES, origins[: len(NAMES)])),
            base_preds,
            base_rms,
            MAX_PATH_M,
            ground,
        )
        baseline_bearings: dict[str, dict | None] = {}
        for key in NAMES:
            b_entry = base_fusion["bearings"].get(key)
            if b_entry is None or base_fusion["is_clutter"]:
                baseline_bearings[key] = None
            else:
                baseline_bearings[key] = {
                    "azimuth_deg": b_entry["azimuth_deg"],
                    "elevation_deg": b_entry["elevation_deg"],
                    "confidence": b_entry["confidence"],
                }

        predicted_class = base_fusion["predicted_class"]
        class_confidence = base_fusion["class_confidence"]
        is_clutter = base_fusion["is_clutter"]

        response: dict = {
            "v": 2,
            "type": "doa",
            "session": scene["session"],
            "seq": seq,
            "mode": mode,
            "audio_revision": revision,
            "audio_clip": self.wav_name,
            "audio_source": ("RECORDED" if self.recording is not None
                             else "REAL-WAV" if self.wav is not None else "SYNTH"),
            "predicted_class": predicted_class,
            "class_confidence": class_confidence,
            "is_clutter": is_clutter,
            "bearings": baseline_bearings,
            "reflection_delay_ms": None if delay is None or not self.gain else delay[:3].round(3).tolist(),
        }

        if network:
            net_origins = dict(zip(NETWORK_NAMES, origins[len(NAMES) :]))
            net_preds = dict(zip(NETWORK_NAMES, raw_preds[len(NAMES) :]))
            net_rms = dict(zip(NETWORK_NAMES, rms[len(NAMES) :].tolist()))
            net_fusion = fuse_ai_seld_network(net_origins, net_preds, net_rms, MAX_PATH_M, ground)

            # Central 7-node AI fusion determines network-wide target identification & clutter rejection
            response["predicted_class"] = net_fusion["predicted_class"]
            response["class_confidence"] = net_fusion["class_confidence"]
            response["is_clutter"] = net_fusion["is_clutter"]
            if net_fusion["is_clutter"]:
                for key in NAMES:
                    response["bearings"][key] = None

            baseline = (
                None
                if net_fusion["is_clutter"]
                else baseline_fix(dict(zip(NAMES, origins[: len(NAMES)])), baseline_bearings, MAX_PATH_M)
            )
            fix = net_fusion["fix_m"]
            response["network"] = {
                "predicted_class": net_fusion["predicted_class"],
                "class_confidence": net_fusion["class_confidence"],
                "is_clutter": net_fusion["is_clutter"],
                "bearings": net_fusion["bearings"],
                "fix_cm": None if fix is None else (fix / FLIP).round(3).tolist(),
                "inliers": net_fusion["inliers"],
                "baseline_fix_cm": None if baseline is None else (baseline / FLIP).round(3).tolist(),
            }
        return response


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", default=50050, type=int)
    parser.add_argument("--reflection-gain", default=0.45, type=float)
    parser.add_argument("--checkpoint", type=Path, default=DEFAULT_CHECKPOINT)
    parser.add_argument("--device", choices=("auto", "cpu", "cuda"), default="auto")
    parser.add_argument("--default-class", choices=CLASS_NAMES, default="Quadcopter_Small")
    parser.add_argument("--audio-source", choices=AUDIO_SOURCES, default="hybrid")
    parser.add_argument("--wav-dir", type=Path, default=DEFAULT_WAV_DIR)
    parser.add_argument("--recording", type=Path)
    parser.add_argument("--sensor", choices=NAMES, help="Tower for a single-array eight-channel recording")
    args = parser.parse_args()
    if not 1 <= args.port <= 65535 or not 0 <= args.reflection_gain <= 1:
        parser.error("port must be 1..65535 and reflection gain must be 0..1")
    if args.sensor and not args.recording:
        parser.error("--sensor requires --recording")
    benchmark = Benchmark(args)
    active, last_seq, last_time = None, -1, 0.0
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp:
        udp.bind(("127.0.0.1", args.port))
        logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
        logging.info(
            "AeroSELD Conformer+Multi-ACCDOA FOB v2 listening on 127.0.0.1:%d (%s)",
            args.port,
            benchmark.device,
        )
        while True:
            try:
                raw, peer = udp.recvfrom(MAX_PACKET_BYTES + 1)
                scene = json.loads(raw)
                if len(raw) > MAX_PACKET_BYTES or (scene.get("v"), scene.get("type")) != (2, "scene"):
                    continue
                session, seq = scene["session"], scene["seq"]
                if str(UUID(session)) != session or type(seq) is not int or not 0 <= seq < 2**31:
                    continue
                sender = (peer, session)
                now = time.monotonic()
                new_session = sender != active
                if (new_session and now - last_time < 1.0) or (not new_session and seq <= last_seq):
                    continue
                reply = benchmark.frame(scene, new_session or seq != last_seq + 1, new_session)
                active, last_seq, last_time = sender, seq, now
                if reply is not None:
                    packet = json.dumps(reply, allow_nan=False, separators=(",", ":")).encode("utf-8")
                    if len(packet) > MAX_PACKET_BYTES:
                        raise ValueError("DOA packet exceeds datagram limit")
                    udp.sendto(packet, peer)
            except KeyboardInterrupt:
                break
            except (ValueError, TypeError, AttributeError, KeyError, OSError, RecursionError) as error:
                logging.warning("Dropped FOB datagram: %s", error)


if __name__ == "__main__":
    main()
