"""FOB v2: a three-array baseline and an optional seven-array benchmark."""
import argparse
import json
import logging
import socket
import time
from itertools import product
from pathlib import Path
from uuid import UUID

import numpy as np
import torch

from doa import C, SR
from fob_fusion import baseline_fix, robust_fix
from masksrp import MaskSrp
from scenes import N

ROOT = Path(__file__).resolve().parents[2] / "seld"
NAMES = ("West", "North", "East")
NETWORK_NAMES = ("C", "N1", "N2", "N3", "N4", "N5", "N6")
CHUNK = SR // 5
FLIP = np.array([.01, -.01, .01])
MAX_PATH_M = 3000
MAX_PACKET_BYTES = 4096
HISTORY = int(MAX_PATH_M * SR / C) + CHUNK + 2
HISTORY_AXIS = np.arange(HISTORY + CHUNK)


def coordinates(value, shape):
    result = np.asarray(value, dtype=float)
    if result.shape != shape or not np.all(np.isfinite(result)) or np.any(abs(result) > 1e9):
        raise ValueError(f"expected finite coordinates of shape {shape}")
    return result


class SignedMaskSrp(MaskSrp):
    def __init__(self, original):
        super().__init__()
        self.load_state_dict(original.state_dict())
        lower = self.grid[self.grid[:, 2] > 0] * self.grid.new_tensor([1., 1., -1.])
        self.grid = torch.cat((self.grid, lower))
        self.cached_steering = None

    def steering(self, mics):
        if self.cached_steering is None:
            self.cached_steering = super().steering(mics)
        return self.cached_steering


class Benchmark:
    def __init__(self, args):
        torch.set_num_threads(min(4, torch.get_num_threads()))
        self.model = MaskSrp().eval()
        self.model.load_state_dict(torch.load(args.checkpoint, weights_only=True, map_location="cpu"))
        self.network_model = None
        # The virtual arrays resolve elevation with 20 cm of vertical aperture.
        self.virtual_mics = .10 * np.array(list(product((-1, 1), repeat=3)))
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
        self.steering_mics = torch.tensor(self.mics, dtype=torch.float32)
        self.gain = args.reflection_gain
        self.rng = np.random.default_rng(42)
        self.history = np.zeros(HISTORY)
        self.window = np.zeros((3, 8, N), dtype=np.float32)
        self.previous = None
        self.flight_epoch = 0
        self.samples = 0
        self.replay_start = 0

    def synthesize(self, seq, source, origins, ground_z):
        microphones = origins[:, None, :] + self.virtual_mics
        image = source.copy()
        image[2] = 2 * ground_z - source[2]
        paths = np.linalg.norm(np.stack((source, image))[:, None, None, :] - microphones, axis=-1)
        if paths.max() > MAX_PATH_M:
            raise ValueError(f"propagation path exceeds {MAX_PATH_M} m")
        start = paths if self.previous is None else self.previous
        self.previous = paths
        offsets = np.arange(CHUNK)
        t = (seq * CHUNK + offsets) / SR
        harmonics = np.arange(1, 23)[:, None]
        wave = (np.sin(2 * np.pi * 137 * harmonics * t + .4 * harmonics) / harmonics).sum(axis=0)
        wave += .35 * self.rng.standard_normal(CHUNK)
        buffer = np.concatenate((self.history, wave))
        self.history = buffer[-HISTORY:]
        distance = start[..., None] + (paths - start)[..., None] * ((offsets + 1) / CHUNK)
        signal = np.interp(HISTORY + offsets - distance * SR / C, HISTORY_AXIS, buffer)
        signal /= np.maximum(1, distance)
        gain = self.gain * (image[2] < ground_z) * (origins[:, 2] > ground_z)
        delay_ms = (paths[1] - paths[0]).mean(axis=1) * (1000 / C)
        return signal[0] + gain[:, None, None] * signal[1], delay_ms

    @torch.inference_mode()
    def infer(self):
        rms = np.sqrt(np.mean(self.window**2, axis=(1, 2)))
        active = np.flatnonzero(rms >= 1e-8)
        results = [None] * len(self.window)
        groups = [(self.model, active[active < len(NAMES)], 1)]
        network_indexes = active[active >= len(NAMES)]
        if len(network_indexes):
            if self.network_model is None:
                self.network_model = SignedMaskSrp(self.model).eval()
            groups.append((self.network_model, network_indexes, 4))

        for model, station_indexes, batch_size in groups:
            for start in range(0, len(station_indexes), batch_size):
                indexes = station_indexes[start:start + batch_size]
                mics = self.steering_mics[0 if self.recording is None else indexes[0]]
                audio = self.window[indexes] / rms[indexes, None, None]
                maps, present = model(torch.from_numpy(audio), mics)
                peaks = maps[:, -2:, 0].mean(1).argmax(1)
                confidence = present[:, -2:, 0].mean(1).sigmoid().tolist()
                for index, (x, y, z), probability in zip(indexes, model.grid[peaks].tolist(), confidence):
                    azimuth = float(np.degrees(np.arctan2(y, x))) % 360
                    results[index] = {
                        "azimuth_deg": azimuth if azimuth < 360 else 0.0,
                        "elevation_deg": float(np.degrees(np.arctan2(z, np.hypot(x, y)))),
                        "confidence": probability,
                    }
        return results

    def frame(self, scene, reset, new_session):
        source = coordinates(scene["source_cm"], (3,)) * FLIP
        origins = coordinates([scene["sensors_cm"][key] for key in NAMES], (3, 3)) * FLIP
        ground = float(coordinates(scene["ground_z_cm"], ())) * .01
        network = self.recording is None and "network_cm" in scene
        if network:
            nodes = scene["network_cm"]
            if not isinstance(nodes, dict) or nodes.keys() != set(NETWORK_NAMES):
                raise ValueError(f"network_cm must contain exactly {', '.join(NETWORK_NAMES)}")
            extra = coordinates([nodes[key] for key in NETWORK_NAMES], (len(NETWORK_NAMES), 3)) * FLIP
            origins = np.concatenate((origins, extra))
        if len(origins) != len(self.window):
            self.window = np.zeros((len(origins), 8, N), dtype=np.float32)
            reset = True
        epoch = scene.get("flight_epoch", 0)
        if type(epoch) is not int or not 0 <= epoch < 2**31:
            raise ValueError("flight_epoch must be a nonnegative int32")
        reset |= self.recording is None and epoch != self.flight_epoch
        self.flight_epoch = epoch
        if reset:
            self.history.fill(0)
            self.window.fill(0)
            self.samples = 0
            self.previous = None
        seq = scene["seq"]
        if new_session:
            self.replay_start = seq
        delay = None
        if self.recording is None:
            audio, delay = self.synthesize(seq, source, origins, ground)
            mode = "REFLECTION" if self.gain else "DIRECT"
        else:
            start = (seq - self.replay_start) * CHUNK
            audio = self.recording[..., start:start + CHUNK]
            if self.recording_sensor is not None:
                channels = np.zeros((3, 8, audio.shape[-1]), dtype=np.float32)
                channels[self.recording_sensor] = audio
                audio = channels
            mode = "RECORDED" if audio.shape[-1] == CHUNK else "REPLAY ENDED"
        bearings = [None] * len(origins)
        if audio.shape[-1] == CHUNK:
            self.window[:, :, :-CHUNK] = self.window[:, :, CHUNK:]
            self.window[:, :, -CHUNK:] = audio
            self.samples += CHUNK
            if self.samples >= N:
                if seq % (6 if network else 3):
                    return None
                bearings = self.infer()
        baseline_bearings = dict(zip(NAMES, bearings))
        response = {"v": 2, "type": "doa", "session": scene["session"], "seq": seq,
                    "mode": mode, "bearings": baseline_bearings,
                    "reflection_delay_ms": None if delay is None or not self.gain else delay[:3].round(3).tolist()}
        if network:
            network_bearings = dict(zip(NETWORK_NAMES, bearings[len(NAMES):]))
            baseline = baseline_fix(dict(zip(NAMES, origins)), baseline_bearings, MAX_PATH_M)
            fix, inliers = robust_fix(dict(zip(NETWORK_NAMES, origins[len(NAMES):])),
                                     network_bearings, MAX_PATH_M, ground)
            response["network"] = {
                "bearings": network_bearings,
                "fix_cm": None if fix is None else (fix / FLIP).round(3).tolist(),
                "inliers": inliers,
                "baseline_fix_cm": None if baseline is None else (baseline / FLIP).round(3).tolist(),
            }
        return response


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", default=50050, type=int)
    parser.add_argument("--reflection-gain", default=.45, type=float)
    parser.add_argument("--checkpoint", type=Path, default=ROOT / "output/field/mask_field.pt")
    parser.add_argument("--recording", type=Path)
    parser.add_argument("--sensor", choices=NAMES, help="Tower for a single-array eight-channel recording")
    args = parser.parse_args()
    if not 1 <= args.port <= 65535 or not 0 <= args.reflection_gain <= 1:
        parser.error("port must be 1..65535 and reflection gain must be 0..1")
    if args.sensor and not args.recording:
        parser.error("--sensor requires --recording")
    benchmark = Benchmark(args)
    active, last_seq, last_time = None, -1, 0
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp:
        udp.bind(("127.0.0.1", args.port))
        logging.basicConfig(level=logging.INFO)
        logging.info("FOB v2 listening on 127.0.0.1:%d", args.port)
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
                if (new_session and now - last_time < 1) or (not new_session and seq <= last_seq):
                    continue
                reply = benchmark.frame(scene, new_session or seq != last_seq + 1, new_session)
                active, last_seq, last_time = sender, seq, now
                if reply is not None:
                    packet = json.dumps(reply, allow_nan=False, separators=(",", ":")).encode()
                    if len(packet) > MAX_PACKET_BYTES:
                        raise ValueError("DOA packet exceeds datagram limit")
                    udp.sendto(packet, peer)
            except KeyboardInterrupt:
                break
            except (ValueError, TypeError, AttributeError, KeyError, OSError, RecursionError) as error:
                logging.warning("Dropped FOB datagram: %s", error)
