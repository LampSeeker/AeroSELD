"""FOB v2: 7-node distributed AeroSELD Conformer + Multi-ACCDOA server with content-based clutter gate & 5 Hz XAI telemetry."""

from __future__ import annotations

import argparse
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
    AUDIO_SOURCES,
    CLASS_NAMES,
    DEFAULT_WAV_DIR,
    ContinuousSignatureGenerator,
    load_wav_pool,
    select_wav,
    wav_samples,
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
MAX_PACKET_BYTES = 8192
HISTORY = int(MAX_PATH_M * SR / C) + CHUNK + 2
HISTORY_AXIS = np.arange(HISTORY + CHUNK)
# Subtle sensor/ambient noise floor so SNR scales realistically with 30 m..1,400 m range
SENSOR_NOISE_STD = 8.5e-5


def _build_log24_filterbank(n_fft: int = 1024, sr: int = SR, n_bands: int = 24) -> np.ndarray:
    freqs = np.fft.rfftfreq(n_fft, 1.0 / sr)
    edges = 20.0 * ((7600.0 / 20.0) ** (np.linspace(0.0, 1.0, n_bands + 2)))
    fb = np.zeros((len(freqs), n_bands), dtype=np.float32)
    for b in range(n_bands):
        lo, mid, hi = edges[b], edges[b + 1], edges[b + 2]
        up = (freqs - lo) / max(mid - lo, 1e-6)
        dn = (hi - freqs) / max(hi - mid, 1e-6)
        w = np.maximum(0.0, np.minimum(up, dn))
        fb[:, b] = w / max(float(w.sum()), 1e-8)
    return fb


LOG24_FB = _build_log24_filterbank()


def extract_oscilloscope_trace(mono_recent: np.ndarray, n_points: int = 64, scale: float = 1.0) -> list[int]:
    """Extract a triggered, peak-preserving 72 ms DSO waveform trace quantized to [-100, +100]."""
    win = 1152  # 72 ms @ 16 kHz -> shows ~2 blade-slap pulses (27 Hz), ~9 fixed-wing cycles, or ~18 quad cycles
    buf = mono_recent[-max(win * 2, 3200) :]
    if len(buf) < win:
        buf = np.pad(buf, (win - len(buf), 0))

    # Rising zero-crossing / peak trigger search in the latest chunk for stable oscilloscope phase
    search = buf[-win - 640 : -win + 1] if len(buf) >= win + 640 else buf[: max(1, len(buf) - win)]
    trig = len(buf) - win
    if len(search) > 4:
        zc = np.flatnonzero((search[:-1] <= 0.0) & (search[1:] > 0.0))
        if len(zc) > 0:
            best_z = max(zc[-min(8, len(zc)) :], key=lambda idx: float(np.max(np.abs(buf[idx : idx + 160]))))
            trig = int(best_z)
    seg = buf[trig : trig + win]
    peak = max(float(np.percentile(np.abs(buf), 99.2)), 1e-7)
    normed = np.clip((seg / peak) * scale, -1.0, 1.0)

    # Signed max-abs decimation preserves sharp HF ripples and bird-chirp spikes without aliasing
    blocks = normed[: (win // n_points) * n_points].reshape(n_points, -1)
    idx_max = np.argmax(np.abs(blocks), axis=1)
    sampled = blocks[np.arange(n_points), idx_max]
    return [int(round(float(v) * 100.0)) for v in sampled]


def extract_spectrum_24(multi_ch_recent: np.ndarray) -> list[int]:
    """Compute 24-band log-frequency spectrum (20 Hz .. 7.6 kHz) quantized to [0, 100]."""
    seg = multi_ch_recent[:, -4096:]  # last 0.256 s across 8 mics
    if seg.shape[-1] < 1024:
        return [0] * 24
    hop = 512
    n_fft = 1024
    win = np.hanning(n_fft).astype(np.float32)
    frames = []
    for start in range(0, seg.shape[-1] - n_fft + 1, hop):
        spec = np.fft.rfft(seg[:, start : start + n_fft] * win[None, :], axis=-1)
        frames.append(np.mean(np.abs(spec) ** 2, axis=0))
    psd = np.mean(frames, axis=0)
    band_e = psd @ LOG24_FB
    log_db = 10.0 * np.log10(np.maximum(band_e, 1e-16))
    hi = float(np.max(log_db))
    lo = max(hi - 34.0, float(np.min(log_db)) - 2.0)
    norm = np.clip((log_db - lo) / max(hi - lo, 1e-4), 0.03, 1.0)
    return [int(round(float(v) * 100.0)) for v in norm]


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
        self.wav_pool = (
            load_wav_pool(getattr(args, "wav_dir", DEFAULT_WAV_DIR))
            if self.recording is None
            else {}
        )
        self.signature = None
        self.wav = None
        self.wav_name = ""
        self.wav_cursor = 0
        self.history = self.emit(HISTORY)
        self.window = np.zeros((3, 8, WINDOW_SAMPLES), dtype=np.float32)
        self.previous = None
        self.prev_source_m = None
        self.flight_epoch = 0
        self.samples = 0
        self.replay_start = 0

    def emit(self, count: int, radial_speed_mps: float = 0.0) -> np.ndarray:
        if self.wav is None:
            return self.sig_gen.next_chunk(count, self.source_class, radial_speed_mps=radial_speed_mps).astype(
                np.float64
            )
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

        radial_speed = 0.0
        if self.prev_source_m is not None:
            vel = (source - self.prev_source_m) / (CHUNK / SR)
            to_center = -source / max(float(np.linalg.norm(source)), 1.0)
            radial_speed = float(np.dot(vel, to_center))
        self.prev_source_m = source.copy()

        offsets = np.arange(CHUNK)
        wave = self.emit(CHUNK, radial_speed_mps=radial_speed)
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
        if (
            not isinstance(preset, str)
            or len(preset) > 128
            or override not in ("", "synthetic", "hybrid")
            or type(revision) is not int
            or not 0 <= revision < 2**31
        ):
            raise ValueError("invalid audio preset, source, or revision")
        if self.recording is None:
            selection = (req_class, preset, override, revision)
            if selection != self.signature:
                if self.signature is not None:
                    logging.info(
                        "Switching active acoustic signature: %s -> %s (preset=%s, src=%s)",
                        self.source_class,
                        req_class,
                        preset or "-",
                        override or self.audio_source,
                    )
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
            self.prev_source_m = None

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
            # Full 5 Hz real-time telemetry & inference once 0.8 s (4 chunks) warmup has arrived
            min_ready = min(WINDOW_SAMPLES, CHUNK * 4)
            if self.samples >= min_ready:
                if self.samples < WINDOW_SAMPLES:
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

        # Default representative node telemetry (overridden by best 7-node array when network_cm is active)
        rep_idx = int(np.argmax(rms[: len(NAMES)])) if len(rms) >= len(NAMES) else 0
        waveform_64 = extract_oscilloscope_trace(self.window[rep_idx, 0, -3200:])
        spectrum_24 = extract_spectrum_24(self.window[rep_idx, :, -4096:])
        class_norms = base_fusion["class_norms"]
        node_votes: list[dict] = []

        response: dict = {
            "v": 2,
            "type": "doa",
            "session": scene["session"],
            "seq": seq,
            "mode": mode,
            "audio_revision": revision,
            "audio_clip": self.wav_name,
            "audio_source": (
                "RECORDED"
                if self.recording is not None
                else "REAL-WAV"
                if self.wav is not None
                else "SYNTH"
            ),
            "predicted_class": predicted_class,
            "class_confidence": class_confidence,
            "is_clutter": is_clutter,
            "waveform_64": waveform_64,
            "spectrum_24": spectrum_24,
            "class_norms": class_norms,
            "node_votes": node_votes,
            "bearings": baseline_bearings,
            "reflection_delay_ms": None if delay is None or not self.gain else delay[:3].round(3).tolist(),
        }

        if network:
            net_slice = slice(len(NAMES), len(NAMES) + len(NETWORK_NAMES))
            net_origins = dict(zip(NETWORK_NAMES, origins[net_slice]))
            net_preds = dict(zip(NETWORK_NAMES, raw_preds[net_slice]))
            net_rms_arr = rms[net_slice]
            net_rms = dict(zip(NETWORK_NAMES, net_rms_arr.tolist()))
            net_fusion = fuse_ai_seld_network(net_origins, net_preds, net_rms, MAX_PATH_M, ground)

            # Extract representative 64-pt waveform & 24-band Log-Mel spectrum from highest-SNR network node
            best_net_local = int(np.argmax(net_rms_arr))
            best_net_global = len(NAMES) + best_net_local
            rep_node_id = NETWORK_NAMES[best_net_local]
            max_net_rms = max(float(net_rms_arr[best_net_local]), 1e-8)

            response["waveform_64"] = extract_oscilloscope_trace(self.window[best_net_global, 0, -3200:])
            response["spectrum_24"] = extract_spectrum_24(self.window[best_net_global, :, -4096:])
            response["class_norms"] = net_fusion["class_norms"]
            response["rep_node"] = rep_node_id

            inlier_set = set(net_fusion["inliers"])
            votes_list: list[dict] = []
            for local_i, node_id in enumerate(NETWORK_NAMES):
                g_idx = len(NAMES) + local_i
                pred_i = net_preds.get(node_id)
                rel_amp = float(np.clip(np.sqrt(net_rms_arr[local_i] / max_net_rms), 0.20, 1.0))
                w32 = extract_oscilloscope_trace(self.window[g_idx, 0, -3200:], n_points=32, scale=rel_amp)
                if pred_i is None:
                    votes_list.append({"id": node_id, "cls": "NONE", "conf": 0.0, "state": "OUTLIER", "wave_32": w32})
                else:
                    if pred_i["is_clutter"] or net_fusion["is_clutter"]:
                        st = "CLUTTER" if pred_i["is_clutter"] else "OUTLIER"
                    elif node_id in inlier_set:
                        st = "INLIER"
                    else:
                        st = "OUTLIER"
                    votes_list.append(
                        {
                            "id": node_id,
                            "cls": pred_i["predicted_class"],
                            "conf": round(float(pred_i["class_confidence"]), 3),
                            "state": st,
                            "wave_32": w32,
                        }
                    )
            response["node_votes"] = votes_list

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
