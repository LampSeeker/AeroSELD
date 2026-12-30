"""Acoustic signature synthesizer for AeroSELD 4-class target & clutter modeling.

Classes:
  0: Quadcopter_Small  - 180~380 Hz fundamental BPF (4 async rotors) + rich HF harmonics
  1: FixedWing_UAV     - 90~160 Hz continuous piston/prop engine + Doppler shift profile
  2: Helicopter_Heavy  - 20~35 Hz strong low-frequency main-rotor blade-slap modulation
  3: Ambient_Clutter   - Mountain wind gusts (broadband turbulence) + bird chirps (HF FM sweeps)
"""

from __future__ import annotations

import math
from pathlib import Path
import wave
from dataclasses import dataclass
import numpy as np
import torch

SR = 16000
SPEED_OF_SOUND = 343.0

CLASS_NAMES: tuple[str, ...] = (
    "Quadcopter_Small",
    "FixedWing_UAV",
    "Helicopter_Heavy",
    "Ambient_Clutter",
)

HUD_SHORT_LABELS: dict[str, str] = {
    "Quadcopter_Small": "QUAD-UAV",
    "FixedWing_UAV": "FIXED-UAV",
    "Helicopter_Heavy": "HEAVY-HELI",
    "Ambient_Clutter": "CLUTTER",
}

AIRCRAFT_CLASS_INDICES: tuple[int, ...] = (0, 1, 2)
CLUTTER_CLASS_INDEX: int = 3


AUDIO_SOURCES = ("synthetic", "wav", "hybrid")
DEFAULT_WAV_DIR = Path(__file__).resolve().parents[1] / "_orca_workspace/04_sim_bridge/assets/wav"
WAV_CLASSES = ("quadcopter", "fixed_wing", "helicopter", "clutter")


def load_wav_pool(directory: Path) -> dict[str, dict[str, np.ndarray]]:
    pool = {}
    for name, folder in zip(CLASS_NAMES, WAV_CLASSES):
        clips = {}
        for path in sorted((directory / folder).glob("*.wav")):
            with wave.open(str(path), "rb") as wav:
                if (wav.getframerate(), wav.getnchannels(), wav.getsampwidth()) != (SR, 1, 2):
                    raise ValueError(f"{path}: expected 16 kHz mono PCM16")
                pcm = np.frombuffer(wav.readframes(wav.getnframes()), dtype="<i2")
                if len(pcm) < 2 or len(pcm) != wav.getnframes() or not pcm.any():
                    raise ValueError(f"{path}: expected a complete, non-silent clip")
                clips[path.stem] = pcm.astype(np.float32) / 32768.0
        pool[name] = clips
    return pool


def select_wav(pool, class_name, preset, mode):
    if mode == "synthetic":
        return None
    clips = pool.get(class_name, {})
    clip = clips.get(preset) if preset else next(iter(clips.values()), None)
    if clip is None and mode == "wav":
        raise ValueError(f"No WAV for {class_name} ({preset or 'default'})")
    return clip


def wav_samples(clip, cursor, count):
    return clip[(cursor + np.arange(count)) % len(clip)]


# Hold out complete recordings, including both types of clutter.
WAV_HOLDOUT = {"drone_hexa_h520e_payload", "birds_dawn_03", "wind_gust_03"}


def _rms_normalize_np(wave: np.ndarray, target_rms: float = 1.0) -> np.ndarray:
    rms = float(np.sqrt(np.mean(np.square(wave)) + 1e-10))
    return (wave * (target_rms / rms)).astype(np.float32)


def _rms_normalize_torch(wave: torch.Tensor, dim: int = -1) -> torch.Tensor:
    return wave / wave.square().mean(dim=dim, keepdim=True).clamp(min=1e-10).sqrt()


def _colored_noise_torch(noise: torch.Tensor, curve_fn) -> torch.Tensor:
    n = noise.shape[-1]
    freq = torch.fft.rfftfreq(n, d=1.0 / SR, device=noise.device)
    spec = torch.fft.rfft(noise) * curve_fn(freq)
    return _rms_normalize_torch(torch.fft.irfft(spec, n=n), dim=-1)


def _rand_uniform(gen: torch.Generator, shape: tuple[int, ...], low: float, high: float, device: torch.device) -> torch.Tensor:
    return low + (high - low) * torch.rand(shape, generator=gen, device=device)


# ---------------------------------------------------------------------------
# PyTorch Batched Synthesizer (for fast GPU Conformer + Multi-ACCDOA training)
# ---------------------------------------------------------------------------

def synthesize_quadcopter_batch(gen: torch.Generator, batch: int, length: int, device: torch.device) -> torch.Tensor:
    """180~380 Hz BPF across 4 slightly asynchronous rotors + HF harmonics up to 6.8 kHz."""
    t = torch.arange(length, device=device, dtype=torch.float32) / SR
    f0 = _rand_uniform(gen, (batch, 1, 1), 180.0, 380.0, device)
    rotor_detune = _rand_uniform(gen, (batch, 4, 1), 0.955, 1.045, device)
    wobble_rate = _rand_uniform(gen, (batch, 4, 1), 0.6, 3.2, device)
    wobble_depth = _rand_uniform(gen, (batch, 4, 1), 0.012, 0.038, device)
    wobble_phase = _rand_uniform(gen, (batch, 4, 1), 0.0, 2.0 * math.pi, device)

    inst_freq = f0 * rotor_detune * (1.0 + wobble_depth * torch.sin(2.0 * math.pi * wobble_rate * t + wobble_phase))
    phase = 2.0 * math.pi * torch.cumsum(inst_freq / SR, dim=-1)

    tilt = _rand_uniform(gen, (batch, 1, 1), 0.50, 0.80, device)
    out = torch.zeros((batch, 4, length), device=device, dtype=torch.float32)
    nyquist_guard = 7400.0
    for k in range(1, 25):
        valid = (k * f0 <= nyquist_guard).float()
        amp = (k ** (-tilt)) * _rand_uniform(gen, (batch, 4, 1), 0.45, 1.05, device) * valid
        phi0 = _rand_uniform(gen, (batch, 4, 1), 0.0, 2.0 * math.pi, device)
        out = out + amp * torch.sin(k * phase + phi0)

    tonal = _rms_normalize_torch(out.sum(dim=1))
    vortex_noise = torch.randn((batch, length), generator=gen, device=device)
    vortex = _colored_noise_torch(
        vortex_noise,
        lambda f: ((f / 1800.0).clamp(0.03, 1.2)) / (1.0 + (f / 5800.0) ** 3),
    )
    mix = tonal + _rand_uniform(gen, (batch, 1), 0.18, 0.48, device) * vortex
    return _rms_normalize_torch(mix)


def synthesize_fixedwing_batch(gen: torch.Generator, batch: int, length: int, device: torch.device) -> torch.Tensor:
    """90~160 Hz continuous piston-prop engine + smooth Doppler radial velocity sweep."""
    t = torch.arange(length, device=device, dtype=torch.float32) / SR
    t_centered = t - 0.5 * (length / SR)

    f0 = _rand_uniform(gen, (batch, 1), 90.0, 160.0, device)
    # Smooth flyby / approach radial velocity change -> physical Doppler frequency glide
    v_radial_start = _rand_uniform(gen, (batch, 1), -36.0, 36.0, device)
    v_radial_accel = _rand_uniform(gen, (batch, 1), -14.0, 14.0, device)
    v_radial = (v_radial_start + v_radial_accel * t_centered).clamp(-45.0, 45.0)
    doppler = SPEED_OF_SOUND / (SPEED_OF_SOUND - v_radial)

    rpm_drift = 1.0 + 0.006 * torch.sin(
        2.0 * math.pi * _rand_uniform(gen, (batch, 1), 0.15, 0.7, device) * t
        + _rand_uniform(gen, (batch, 1), 0.0, 2.0 * math.pi, device)
    )
    inst_freq = f0 * doppler * rpm_drift
    phase = 2.0 * math.pi * torch.cumsum(inst_freq / SR, dim=-1)

    # 4-stroke firing sub-harmonic (0.5 * BPF) + strong low-mid harmonics with steeper HF roll-off
    sub_amp = _rand_uniform(gen, (batch, 1), 0.20, 0.55, device)
    out = sub_amp * torch.sin(0.5 * phase + _rand_uniform(gen, (batch, 1), 0.0, 2.0 * math.pi, device))
    tilt = _rand_uniform(gen, (batch, 1), 1.05, 1.40, device)
    for k in range(1, 17):
        amp = (k ** (-tilt)) * _rand_uniform(gen, (batch, 1), 0.55, 1.15, device)
        phi0 = _rand_uniform(gen, (batch, 1), 0.0, 2.0 * math.pi, device)
        out = out + amp * torch.sin(k * phase + phi0)

    tonal = _rms_normalize_torch(out)
    exhaust = _colored_noise_torch(
        torch.randn((batch, length), generator=gen, device=device),
        lambda f: ((f / 140.0).clamp(0.1, 1.0)) / (1.0 + (f / 750.0) ** 2.5),
    )
    mix = tonal + _rand_uniform(gen, (batch, 1), 0.14, 0.35, device) * exhaust
    return _rms_normalize_torch(mix)


def synthesize_helicopter_batch(gen: torch.Generator, batch: int, length: int, device: torch.device) -> torch.Tensor:
    """20~35 Hz strong low-frequency main-rotor blade-slap impulse & AM modulation."""
    t = torch.arange(length, device=device, dtype=torch.float32) / SR
    f_slap = _rand_uniform(gen, (batch, 1), 20.0, 35.0, device)
    wobble = 1.0 + 0.008 * torch.sin(
        2.0 * math.pi * _rand_uniform(gen, (batch, 1), 0.2, 0.8, device) * t
        + _rand_uniform(gen, (batch, 1), 0.0, 2.0 * math.pi, device)
    )
    slap_phase = 2.0 * math.pi * torch.cumsum((f_slap * wobble) / SR, dim=-1) + _rand_uniform(
        gen, (batch, 1), 0.0, 2.0 * math.pi, device
    )

    # Impulsive BVI blade-slap harmonic train (20..550 Hz)
    thump = torch.zeros((batch, length), device=device, dtype=torch.float32)
    for k in range(1, 20):
        # Asymmetric slap pulse weighting emphasizes k=1..10 low-frequency thump
        amp = math.exp(-0.14 * (k - 1)) * _rand_uniform(gen, (batch, 1), 0.7, 1.15, device)
        thump = thump + amp * torch.cos(k * slap_phase + 0.18 * k)
    thump = _rms_normalize_torch(thump)

    # Strong periodic slap AM envelope modulating low-mid rotor wash (60..1100 Hz)
    sharpness = _rand_uniform(gen, (batch, 1), 2.5, 4.5, device)
    envelope = 0.22 + 0.78 * ((0.5 + 0.5 * torch.cos(slap_phase)).clamp(0.0, 1.0) ** sharpness)
    wash = _colored_noise_torch(
        torch.randn((batch, length), generator=gen, device=device),
        lambda f: ((f / 70.0).clamp(0.15, 1.0)) / (1.0 + (f / 520.0) ** 2.2),
    )

    # Tail-rotor BPF (~4.1 to 4.8x main-rotor slap)
    tail_ratio = _rand_uniform(gen, (batch, 1), 4.1, 4.8, device)
    tail = 0.28 * torch.sin(tail_ratio * slap_phase) + 0.14 * torch.sin(2.0 * tail_ratio * slap_phase + 0.7)

    mix = 0.95 * thump + _rand_uniform(gen, (batch, 1), 0.55, 0.95, device) * (envelope * wash) + tail
    return _rms_normalize_torch(mix)


def synthesize_clutter_batch(gen: torch.Generator, batch: int, length: int, device: torch.device) -> torch.Tensor:
    """Mountain wind gusts (broadband LF buffeting + foliage rustle) & bird chirps (HF FM sweeps)."""
    t = torch.arange(length, device=device, dtype=torch.float32) / SR
    dur = length / SR

    # 1) Mountain wind gusts: surging low-frequency buffeting (<200 Hz) + pine needle rustle (1.2-5.5 kHz)
    gust_env = (
        0.55
        + 0.45 * torch.sin(2.0 * math.pi * _rand_uniform(gen, (batch, 1), 0.25, 1.1, device) * t + _rand_uniform(gen, (batch, 1), 0.0, 6.28, device))
    ).clamp(0.12, 1.2)
    lf_wind = _colored_noise_torch(
        torch.randn((batch, length), generator=gen, device=device),
        lambda f: 1.0 / (1.0 + (f / 95.0) ** 2.1),
    )
    foliage = _colored_noise_torch(
        torch.randn((batch, length), generator=gen, device=device),
        lambda f: ((f / 1600.0).clamp(0.02, 1.0)) / (1.0 + (f / 5200.0) ** 2.5),
    )
    wind_mix = gust_env * (
        _rand_uniform(gen, (batch, 1), 0.55, 1.0, device) * lf_wind
        + _rand_uniform(gen, (batch, 1), 0.35, 0.85, device) * foliage
    )

    # 2) High-frequency bird chirp syllables (2.3 - 6.8 kHz FM sweeps, 45 - 135 ms bursts)
    chirps = torch.zeros((batch, length), device=device, dtype=torch.float32)
    n_syllables = 7
    for _ in range(n_syllables):
        center_t = _rand_uniform(gen, (batch, 1), 0.08, max(0.2, dur - 0.08), device)
        width_t = _rand_uniform(gen, (batch, 1), 0.022, 0.065, device)
        tau = (t - center_t) / width_t
        syllable_env = torch.exp(-0.5 * tau.square()) * (tau.abs() < 3.2).float()

        f_start = _rand_uniform(gen, (batch, 1), 2300.0, 5800.0, device)
        f_sweep = _rand_uniform(gen, (batch, 1), -1800.0, 2200.0, device)
        f_trill = _rand_uniform(gen, (batch, 1), 18.0, 55.0, device)
        trill_amp = _rand_uniform(gen, (batch, 1), 0.0, 260.0, device)
        inst_f = (f_start + f_sweep * torch.tanh(0.6 * tau) + trill_amp * torch.sin(2.0 * math.pi * f_trill * t)).clamp(1900.0, 7300.0)
        c_phase = 2.0 * math.pi * torch.cumsum(inst_f / SR, dim=-1)
        active = (_rand_uniform(gen, (batch, 1), 0.0, 1.0, device) < 0.82).float()
        amp = _rand_uniform(gen, (batch, 1), 0.35, 1.0, device) * active
        chirps = chirps + amp * syllable_env * (torch.sin(c_phase) + 0.22 * torch.sin(2.0 * c_phase + 0.5))

    # Mix sub-modes: wind+birds (70%), pure wind gust (15%), dominant bird chirps + light breeze (15%)
    mode_u = _rand_uniform(gen, (batch, 1), 0.0, 1.0, device)
    w_gain = torch.where(mode_u < 0.15, torch.full_like(mode_u, 1.0), torch.where(mode_u > 0.85, torch.full_like(mode_u, 0.30), torch.full_like(mode_u, 0.72)))
    c_gain = torch.where(mode_u < 0.15, torch.full_like(mode_u, 0.0), torch.where(mode_u > 0.85, torch.full_like(mode_u, 1.15), torch.full_like(mode_u, 0.85)))
    if float(chirps.abs().max()) > 1e-6:
        chirps = chirps / chirps.square().mean(dim=-1, keepdim=True).clamp(min=1e-6).sqrt()
    return _rms_normalize_torch(w_gain * _rms_normalize_torch(wind_mix) + c_gain * chirps)


def synthesize_class_batch(
    class_idx: int,
    gen: torch.Generator,
    batch: int,
    length: int,
    device: torch.device,
) -> torch.Tensor:
    if class_idx == 0:
        return synthesize_quadcopter_batch(gen, batch, length, device)
    if class_idx == 1:
        return synthesize_fixedwing_batch(gen, batch, length, device)
    if class_idx == 2:
        return synthesize_helicopter_batch(gen, batch, length, device)
    if class_idx == 3:
        return synthesize_clutter_batch(gen, batch, length, device)
    raise ValueError(f"Invalid class_idx: {class_idx}")


# ---------------------------------------------------------------------------
# Phase-Continuous Real-Time NumPy Chunk Streamer (for 5 Hz UDP Bridge & Demo)
# ---------------------------------------------------------------------------

@dataclass
class SignaturePreset:
    quad_bpf_hz: float = 248.0
    fixed_engine_hz: float = 124.0
    heli_slap_hz: float = 27.0


class ContinuousSignatureGenerator:
    """Stateful, phase-continuous mono source emitter across arbitrary chunk sizes."""

    def __init__(self, seed: int = 42, preset: SignaturePreset | None = None):
        self.rng = np.random.default_rng(seed)
        self.preset = preset or SignaturePreset()
        self.current_class = "Quadcopter_Small"
        self.sample_cursor = 0
        self.quad_phases = self.rng.uniform(0.0, 2.0 * np.pi, size=4)
        self.fixed_phase = float(self.rng.uniform(0.0, 2.0 * np.pi))
        self.heli_phase = float(self.rng.uniform(0.0, 2.0 * np.pi))
        self.lp_state = 0.0
        self.bp_state1 = 0.0
        self.bp_state2 = 0.0

    def reset(self, class_name: str | None = None) -> None:
        if class_name is not None:
            if class_name not in CLASS_NAMES:
                raise ValueError(f"Unknown signature class: {class_name}")
            self.current_class = class_name
        self.sample_cursor = 0
        self.lp_state = 0.0
        self.bp_state1 = 0.0
        self.bp_state2 = 0.0

    def _lowpass_stream(self, x: np.ndarray, alpha: float) -> np.ndarray:
        out = np.empty_like(x, dtype=np.float64)
        state = self.lp_state
        one_minus = 1.0 - alpha
        for i in range(len(x)):
            state = alpha * x[i] + one_minus * state
            out[i] = state
        self.lp_state = state
        return out

    def next_chunk(self, num_samples: int, class_name: str | None = None, radial_speed_mps: float = 0.0) -> np.ndarray:
        if class_name is not None and class_name != self.current_class:
            if class_name not in CLASS_NAMES:
                raise ValueError(f"Unknown signature class: {class_name}")
            self.current_class = class_name

        idx = self.sample_cursor + np.arange(num_samples, dtype=np.float64)
        t = idx / SR
        self.sample_cursor += num_samples
        white = self.rng.standard_normal(num_samples)
        prev_w = self.bp_state1
        hf_hiss = np.empty_like(white)
        hf_hiss[0] = white[0] - prev_w
        hf_hiss[1:] = np.diff(white)
        self.bp_state1 = float(white[-1])

        if self.current_class == "Quadcopter_Small":
            # 248 Hz BPF (within 180-380 Hz) across 4 detuned rotors + rich HF harmonics
            detunes = np.array([0.968, 0.991, 1.012, 1.034])
            wobble_rates = np.array([1.1, 1.6, 2.0, 2.5])
            tonal = np.zeros(num_samples, dtype=np.float64)
            for r_idx in range(4):
                inst_f = self.preset.quad_bpf_hz * detunes[r_idx] * (1.0 + 0.022 * np.sin(2.0 * np.pi * wobble_rates[r_idx] * t + r_idx))
                dphi = 2.0 * np.pi * inst_f / SR
                phi = self.quad_phases[r_idx] + np.cumsum(dphi)
                self.quad_phases[r_idx] = float(phi[-1] % (2.0 * np.pi))
                for k in range(1, 23):
                    if k * self.preset.quad_bpf_hz > 7200.0:
                        break
                    tonal += (k ** -0.64) * np.sin(k * phi + 0.35 * k)
            wave = (0.28 * tonal + 0.22 * hf_hiss) * 0.88
            return wave.astype(np.float32)

        if self.current_class == "FixedWing_UAV":
            # 124 Hz (within 90-160 Hz) continuous engine + optional additional Doppler factor
            doppler = SPEED_OF_SOUND / max(120.0, SPEED_OF_SOUND - float(np.clip(radial_speed_mps, -45.0, 45.0)))
            inst_f = self.preset.fixed_engine_hz * doppler * (1.0 + 0.005 * np.sin(2.0 * np.pi * 0.35 * t))
            phi = self.fixed_phase + np.cumsum(2.0 * np.pi * inst_f / SR)
            self.fixed_phase = float(phi[-1] % (2.0 * np.pi))
            tonal = 0.38 * np.sin(0.5 * phi)
            for k in range(1, 15):
                tonal += (k ** -1.20) * np.sin(k * phi + 0.5 * k)
            rumble = self._lowpass_stream(white, alpha=0.14) * 2.4
            wave = (tonal + 0.28 * rumble) * 1.08
            return wave.astype(np.float32)

        if self.current_class == "Helicopter_Heavy":
            # 27 Hz (within 20-35 Hz) strong low-frequency main-rotor blade slap
            inst_f = self.preset.heli_slap_hz * (1.0 + 0.006 * np.sin(2.0 * np.pi * 0.4 * t))
            phi = self.heli_phase + np.cumsum(2.0 * np.pi * inst_f / SR)
            self.heli_phase = float(phi[-1] % (2.0 * np.pi))
            thump = np.zeros(num_samples, dtype=np.float64)
            for k in range(1, 19):
                thump += np.exp(-0.14 * (k - 1)) * np.cos(k * phi + 0.18 * k)
            env = 0.20 + 0.80 * (np.clip(0.5 + 0.5 * np.cos(phi), 0.0, 1.0) ** 3.4)
            wash = self._lowpass_stream(white, alpha=0.18) * 2.1
            tail = 0.30 * np.sin(4.4 * phi) + 0.14 * np.sin(8.8 * phi + 0.6)
            wave = (0.52 * thump + 0.78 * env * wash + tail) * 0.84
            return wave.astype(np.float32)

        # Ambient_Clutter: mountain wind gust (<180 Hz buffeting + 2-5 kHz foliage) + periodic bird FM chirps
        gust_env = 0.58 + 0.42 * np.sin(2.0 * np.pi * 0.48 * t + 0.4) * np.cos(2.0 * np.pi * 0.19 * t)
        lf_wind = self._lowpass_stream(white, alpha=0.045) * 4.2
        wind = gust_env * (0.85 * lf_wind + 0.28 * hf_hiss)

        chirps = np.zeros(num_samples, dtype=np.float64)
        t_mod = np.mod(t, 1.25)
        syllables = (
            (0.16, 0.036, 3200.0, 1450.0),
            (0.31, 0.032, 3600.0, 1650.0),
            (0.52, 0.045, 5200.0, -1500.0),
            (0.86, 0.038, 4100.0, 1300.0),
        )
        for c_t, w_t, f_base, f_delta in syllables:
            tau = (t_mod - c_t) / w_t
            env = np.exp(-0.5 * tau * tau) * (np.abs(tau) < 3.2)
            if np.any(env > 0.0):
                phase_chirp = 2.0 * np.pi * (
                    f_base * (t_mod - c_t) + f_delta * (w_t / 0.6) * np.log(np.cosh(np.clip(0.6 * tau, -10.0, 10.0)))
                )
                chirps += env * (np.sin(phase_chirp) + 0.22 * np.sin(2.0 * phase_chirp + 0.4))
        wave = (0.72 * wind + 1.35 * chirps) * 0.92
        return wave.astype(np.float32)
