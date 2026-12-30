"""Bridge UE world poses to simulated microphone audio and SELD bearings."""

from __future__ import annotations

import argparse
import json
import logging
import socket
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile
from uuid import UUID

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "seld"))
from acoustic_signatures import AUDIO_SOURCES, CLASS_NAMES, DEFAULT_WAV_DIR, load_wav_pool, select_wav, wav_samples, CLUTTER_CLASS_INDEX
from doa import C, FRAME, MICS, SR, locate
from fob_doa import extract_oscilloscope_trace, extract_spectrum_24
from fob_fusion import fuse_ai_seld_network


SENSOR_IDS = tuple(f"SensorNode_{i:02d}" for i in range(1, 5))
TARGET_IDS = tuple(f"TargetDrone_{i:02d}" for i in range(1, 3))
VERSION = 1
DEFAULT_PORT = 50050
MAX_PACKET_BYTES = 1200
PEER_IDLE_S = 1.0
CHUNK_FRAMES = SR // 5
MAX_PATH_M = 1000.0
HISTORY_FRAMES = int(np.ceil(MAX_PATH_M / C * SR)) + 1
HISTORY_AXIS = np.arange(HISTORY_FRAMES + CHUNK_FRAMES)
CHUNK_AXIS = np.arange(CHUNK_FRAMES)
UE_CM_TO_SELD_M = np.array([0.01, -0.01, 0.01])
ROTOR_HZ = (137.0, 211.0)
Estimator = Callable[[np.ndarray], tuple[float, float] | None]


@dataclass(frozen=True)
class Scene:
    session: str
    seq: int
    sensors_cm: np.ndarray
    targets_cm: np.ndarray
    node_distance_m: np.ndarray
    mic_distance_m: np.ndarray
    source_class: str = "Quadcopter_Small"
    audio_preset: str = ""


@dataclass(frozen=True)
class AudioChunk:
    scene: Scene
    discontinuous: bool
    stems: np.ndarray

    @property
    def audio(self) -> np.ndarray:
        return self.stems.sum(axis=0)


def read_positions(message: dict, field: str, ids: tuple[str, ...]) -> np.ndarray:
    positions = message.get(field)
    if not isinstance(positions, dict) or positions.keys() != set(ids):
        raise ValueError(f"{field} must contain exactly {', '.join(ids)}")
    for name in ids:
        vector = positions[name]
        if not isinstance(vector, list) or len(vector) != 3 or any(
            type(value) not in (int, float) or not -1e9 <= value <= 1e9 for value in vector
        ):
            raise ValueError(f"{field}.{name} must be three finite coordinates within ±1e9 cm")
    return np.array([positions[name] for name in ids], dtype=np.float64)


def parse_scene(data: bytes) -> Scene:
    if len(data) > MAX_PACKET_BYTES:
        raise ValueError("scene datagram exceeds 1200 bytes")
    message = json.loads(data.decode("utf-8"))
    if not isinstance(message, dict) or type(message.get("v")) is not int or (
        message["v"], message.get("type")
    ) != (VERSION, "scene"):
        raise ValueError("expected a version 1 scene")
    session = message.get("session")
    if not isinstance(session, str):
        raise ValueError("session must be a canonical UUID v4 string")
    session_id = UUID(session)
    if session_id.version != 4 or str(session_id) != session:
        raise ValueError("session must be a canonical UUID v4 string")
    seq = message.get("seq")
    if type(seq) is not int or not 0 <= seq < 2**31:
        raise ValueError("seq must be a nonnegative int32")
    sensors = read_positions(message, "sensors_cm", SENSOR_IDS)
    targets = read_positions(message, "targets_cm", TARGET_IDS)
    displacement = (targets[:, None, :] - sensors[None, :, :]) * UE_CM_TO_SELD_M
    node_distance = np.linalg.norm(displacement, axis=-1)
    mic_distance = np.linalg.norm(displacement[:, :, None, :] - MICS, axis=-1)
    if np.any(mic_distance > MAX_PATH_M):
        raise ValueError(f"source-to-mic distance exceeds {MAX_PATH_M:g} m")
    source_class = message.get("source_class", "Quadcopter_Small")
    if not isinstance(source_class, str) or source_class not in CLASS_NAMES:
        source_class = "Quadcopter_Small"
    preset = message.get("audio_preset", "")
    if not isinstance(preset, str) or len(preset) > 128:
        raise ValueError("invalid audio_preset")
    return Scene(session, seq, sensors, targets, node_distance, mic_distance, source_class, preset)


class AcousticStream:
    def __init__(self, seed: int = 0, audio_source="hybrid", wav_dir=DEFAULT_WAV_DIR):
        self.audio_source = audio_source
        self.pool = load_wav_pool(wav_dir) if audio_source != "synthetic" else {}
        self.rng = np.random.default_rng(seed)
        self.previous: Scene | None = None
        self.history = np.zeros((len(TARGET_IDS), HISTORY_FRAMES))
        self.phase = self.rng.uniform(0, 2 * np.pi, (len(TARGET_IDS), 12))

    def render(self, scene: Scene, *, discontinuous: bool = False) -> AudioChunk:
        clip = select_wav(self.pool, scene.source_class, scene.audio_preset, self.audio_source)
        previous = self.previous
        discontinuous = discontinuous or previous is None or (
            previous.session != scene.session or previous.seq + 1 != scene.seq
            or (previous.source_class, previous.audio_preset) != (scene.source_class, scene.audio_preset)
        )
        if discontinuous:
            self.history.fill(0)
            previous = scene
        fraction = (CHUNK_AXIS + 1) / CHUNK_FRAMES
        distance_end = scene.mic_distance_m
        distance_start = previous.mic_distance_m
        # Interpolate propagation distance across a pose interval. A retarded-time
        # trajectory model would also account for the position at emission.
        distance = distance_start[..., None] + (distance_end - distance_start)[..., None] * fraction
        read_at = HISTORY_FRAMES + CHUNK_AXIS - distance * (SR / C)
        stems = np.empty(distance.shape, dtype=np.float32)
        harmonic = np.arange(1, self.phase.shape[1] + 1)[:, None]
        t = (scene.seq * CHUNK_FRAMES + CHUNK_AXIS) / SR
        for target, rotor_hz in enumerate(ROTOR_HZ):
            angles = 2 * np.pi * rotor_hz * harmonic * t
            tones = (np.sin(angles + self.phase[target, :, None]) / harmonic).sum(axis=0)
            emitted = 0.15 * (tones + 0.5 * self.rng.standard_normal(CHUNK_FRAMES))
            if clip is not None:
                emitted = wav_samples(clip, scene.seq * CHUNK_FRAMES + target * (len(clip) // 2), CHUNK_FRAMES)
            source = np.concatenate((self.history[target], emitted))
            stems[target] = np.interp(read_at[target], HISTORY_AXIS, source) / np.maximum(1.0, distance[target])
            self.history[target] = source[-HISTORY_FRAMES:]
        self.previous = scene
        return AudioChunk(scene, discontinuous, stems)


def estimate_doa(audio: np.ndarray) -> tuple[float, float] | None:
    if np.any(np.max(np.abs(audio[:, -FRAME:]), axis=1) == 0):
        return None
    return locate(audio)


def doa_packet(chunk: AudioChunk, estimate: Estimator = estimate_doa) -> dict:
    scene = chunk.scene
    bearings = {}
    for target, source in zip(TARGET_IDS, chunk.stems):
        angles = []
        for channels in source:
            bearing = estimate(channels)
            if bearing is None:
                angles.append(None)
                continue
            az, el = map(float, bearing)
            if not np.isfinite(az) or not -90 <= el <= 90:
                raise ValueError("estimator returned invalid AZ/EL")
            az %= 360.0
            angles.append([0.0 if az == 360.0 else az, el])
        bearings[target] = angles
    is_clutter = scene.source_class == CLASS_NAMES[CLUTTER_CLASS_INDEX]
    mix_audio = chunk.audio
    rep_sensor = int(np.argmax(np.mean(mix_audio**2, axis=(1, 2)))) if mix_audio.size else 0
    c_idx = CLASS_NAMES.index(scene.source_class)
    norms = [0.94 if i == c_idx else 0.03 for i in range(len(CLASS_NAMES))]
    return {
        "v": VERSION,
        "type": "doa",
        "session": scene.session,
        "seq": scene.seq,
        "predicted_class": scene.source_class,
        "class_confidence": 0.94,
        "is_clutter": is_clutter,
        "waveform_64": extract_oscilloscope_trace(mix_audio[rep_sensor, 0]) if mix_audio.size else [0] * 64,
        "spectrum_24": extract_spectrum_24(mix_audio[rep_sensor]) if mix_audio.size else [0] * 24,
        "class_norms": norms,
        "node_votes": [
            {"id": sid, "cls": scene.source_class, "conf": 0.94, "state": "CLUTTER" if is_clutter else "INLIER"}
            for sid in SENSOR_IDS
        ],
        "origins_cm": scene.sensors_cm.tolist(),
        "bearings_deg": {k: ([None] * len(SENSOR_IDS) if is_clutter else v) for k, v in bearings.items()},
    }


def save_chunk(directory: Path, chunk: AudioChunk) -> None:
    scene = chunk.scene
    delay = scene.node_distance_m / C
    path = directory / f"{scene.session}_{scene.seq:010d}.npz"
    output = NamedTemporaryFile(dir=directory, suffix=".tmp", delete=False)
    temporary = Path(output.name)
    try:
        with output:
            np.savez(output, sample_rate_hz=SR, seq=scene.seq, session=scene.session,
                     discontinuous=chunk.discontinuous, sensor_ids=SENSOR_IDS, target_ids=TARGET_IDS,
                     origins_cm=scene.sensors_cm, audio=chunk.audio, stems=chunk.stems,
                     node_delay_s=delay, node_tdoa_s=delay - delay[:, :1],
                     mic_delay_s=scene.mic_distance_m / C)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def serve(host: str, port: int, mode: str, audio_dir: Path | None, audio_source="hybrid", wav_dir=DEFAULT_WAV_DIR) -> None:
    if audio_dir is not None:
        audio_dir.mkdir(parents=True, exist_ok=True)
    stream = AcousticStream(audio_source=audio_source, wav_dir=wav_dir)
    active = None
    last_seq = -1
    last_received = 0.0
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp:
        udp.bind((host, port))
        udp.settimeout(0.25)
        logging.info("Listening on %s:%d (%s)", *udp.getsockname(), mode)
        while True:
            try:
                data, peer = udp.recvfrom(65535)
            except (socket.timeout, ConnectionResetError):
                continue
            try:
                scene = parse_scene(data)
            except (ValueError, RecursionError) as error:
                logging.warning("Dropped datagram from %s: %s", peer, error)
                continue
            now = time.monotonic()
            sender = (peer, scene.session)
            new_sender = sender != active
            if new_sender and now - last_received < PEER_IDLE_S:
                continue
            if not new_sender and scene.seq <= last_seq:
                continue
            try:
                chunk = stream.render(scene, discontinuous=new_sender)
            except ValueError as error:
                logging.warning("Dropped scene: %s", error)
                continue
            active, last_seq, last_received = sender, scene.seq, now
            if mode == "doa":
                response = json.dumps(doa_packet(chunk), separators=(",", ":"), allow_nan=False).encode("utf-8")
                try:
                    udp.sendto(response, peer)
                except OSError as error:
                    logging.warning("Could not return DOA to %s: %s", peer, error)
            if audio_dir is not None:
                save_chunk(audio_dir, chunk)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1", help="IPv4 address to bind")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--mode", choices=("doa", "audio"), default="doa")
    parser.add_argument("--audio-dir", type=Path, help="Write one NPZ per accepted scene")
    parser.add_argument("--audio-source", choices=AUDIO_SOURCES, default="hybrid")
    parser.add_argument("--wav-dir", type=Path, default=DEFAULT_WAV_DIR)
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("--port must be in 1..65535")
    if args.mode == "audio" and args.audio_dir is None:
        parser.error("--mode audio requires --audio-dir")
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    try:
        serve(args.host, args.port, args.mode, args.audio_dir, args.audio_source, args.wav_dir)
    except KeyboardInterrupt:
        return


if __name__ == "__main__":
    if '--fob' in sys.argv:
        sys.argv.remove('--fob')
        from fob_doa import main as fob_main

        fob_main()
    else:
        main()
