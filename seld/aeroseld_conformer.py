"""AeroSELD: Lightweight Depthwise Separable Conformer + Multi-ACCDOA for 8-Channel 3D SELD.

Architecture:
  - Input: 8-channel cube microphone array waveform (16 kHz, 20,480 samples = 1.28 s window)
  - Front-end (18 channels x 128 frames @ 100 Hz x 64 bins):
      * Acoustic Content: Log-Mel spectrogram (64 bands, 20..7600 Hz) + local harmonic contrast
      * Spatial Phase:    SALSA-Lite normalized 3D phase-velocity (ux, uy, uz) + 3-axis PHAT coherence
                          + 7-pair wideband sub-sample GCC-PHAT delay profiles (3 axes + 4 diagonals)
  - Backbone:
      * 2D Depthwise-Separable Conv + Channel Squeeze-and-Excitation (SE) Stem (preserves 20-35 Hz AM)
      * Axial Frequency Self-Attention + Position-Preserving Depthwise Frequency Projection
      * 3 x Macaron Depthwise-Separable Conformer Blocks (FFN + Temporal MHSA + DS-Conv1D-SE + FFN)
  - Output:
      * Multi-ACCDOA tensor (B, T_out=32, N_tracks=2, C_classes=4, 3)
        where ||v_{t,n,c}||_2 in (0, 1) encodes class activity confidence and v / ||v||_2 encodes 3D DOA.
"""

from __future__ import annotations

import argparse
from itertools import product
import json
import math
from pathlib import Path
import time
import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F

from acoustic_signatures import (
    AIRCRAFT_CLASS_INDICES,
    CLASS_NAMES,
    CLUTTER_CLASS_INDEX,
    HUD_SHORT_LABELS,
    SPEED_OF_SOUND,
    SR,
    synthesize_class_batch,
    DEFAULT_WAV_DIR, WAV_HOLDOUT, load_wav_pool, wav_samples,
)

WINDOW_SAMPLES = 20480  # 1.28 s @ 16 kHz -> 128 STFT frames @ 10 ms hop -> 32 output frames @ 40 ms
N_FFT = 512
HOP_LENGTH = 160        # 10 ms hop (100 Hz frame rate -> 50 Hz Nyquist resolves 20-35 Hz blade slap)
WIN_LENGTH = 400
N_MELS = 64
NUM_CLASSES = len(CLASS_NAMES)
NUM_TRACKS = 2

# 8-channel 3D cube array (+/- 0.10 m on X, Y, Z; 0.20 m axis baseline, 0.3464 m space diagonal)
CUBE_MICS_M = 0.10 * np.array(list(product((-1.0, 1.0), repeat=3)), dtype=np.float32)
DEFAULT_CHECKPOINT = Path(__file__).resolve().parent / "weights" / "aeroseld_conformer.pt"


def _hz_to_mel(hz: np.ndarray) -> np.ndarray:
    return 2595.0 * np.log10(1.0 + hz / 700.0)


def _mel_to_hz(mel: np.ndarray) -> np.ndarray:
    return 700.0 * (10.0 ** (mel / 2595.0) - 1.0)


def build_mel_filterbank(sr: int = SR, n_fft: int = N_FFT, n_mels: int = N_MELS, fmin: float = 20.0, fmax: float = 7600.0) -> torch.Tensor:
    n_freqs = n_fft // 2 + 1
    fft_freqs = np.linspace(0.0, sr / 2.0, n_freqs, dtype=np.float64)
    mels = np.linspace(_hz_to_mel(np.array(fmin)), _hz_to_mel(np.array(fmax)), n_mels + 2)
    hz_pts = _mel_to_hz(mels)
    fb = np.zeros((n_freqs, n_mels), dtype=np.float32)
    for m in range(n_mels):
        left, center, right = hz_pts[m], hz_pts[m + 1], hz_pts[m + 2]
        up = (fft_freqs - left) / max(center - left, 1e-6)
        down = (right - fft_freqs) / max(right - center, 1e-6)
        tri = np.maximum(0.0, np.minimum(up, down))
        norm = 2.0 / max(right - left, 1e-6)
        fb[:, m] = (tri * norm).astype(np.float32)
    fb /= np.maximum(fb.sum(axis=0, keepdims=True), 1e-8)
    return torch.from_numpy(fb)


class AeroSeldFeatureExtractor(nn.Module):
    """Extracts 18-channel (Log-Mel + SALSA-Lite + Wideband GCC-PHAT) features from 8-ch audio."""

    def __init__(self) -> None:
        super().__init__()
        self.register_buffer("window", torch.hann_window(WIN_LENGTH), persistent=False)
        self.register_buffer("mel_fb", build_mel_filterbank(), persistent=False)

        freqs = torch.fft.rfftfreq(N_FFT, d=1.0 / SR).float()  # (257,)
        self.register_buffer("freqs", freqs, persistent=False)

        # SALSA-Lite phase-to-direction scale: delta_phi = -(2*pi*f*d / c) * u_axis  (for mic_plus * conj(mic_minus))
        # Note: wave from +u reaches +0.10m BEFORE -0.10m (tau = -d*u/c -> phase = +2*pi*f*d*u/c)
        axis_d = 0.20
        denom = (2.0 * math.pi * freqs * axis_d / SPEED_OF_SOUND).clamp(min=2.0 * math.pi * 25.0 * axis_d / SPEED_OF_SOUND)
        alias_weight = torch.exp(-((freqs / 1150.0) ** 2))
        alias_weight[0] = 0.0
        self.register_buffer("salsa_scale", (alias_weight / denom).view(1, 1, -1), persistent=False)

        # Sub-sample GCC-PHAT Fourier steering basis over 64 uniform lags in [-1.15 ms, +1.15 ms]
        taus = torch.linspace(-0.00115, 0.00115, N_MELS, dtype=torch.float32)  # (64,)
        band_mask = ((freqs >= 70.0) & (freqs <= 6800.0)).float().unsqueeze(1)  # (257, 1)
        ang = 2.0 * math.pi * freqs.unsqueeze(1) * taus.unsqueeze(0)            # (257, 64)
        self.register_buffer("gcc_cos", (torch.cos(ang) * band_mask) / 180.0, persistent=False)
        self.register_buffer("gcc_sin", (torch.sin(ang) * band_mask) / 180.0, persistent=False)

        # Cube microphone pairs: (-0.10 -> +0.10) along X, Y, Z and 4 main space diagonals
        self.x_minus = (0, 1, 2, 3)
        self.x_plus = (4, 5, 6, 7)
        self.y_minus = (0, 1, 4, 5)
        self.y_plus = (2, 3, 6, 7)
        self.z_minus = (0, 2, 4, 6)
        self.z_plus = (1, 3, 5, 7)
        self.diag_minus = (0, 1, 2, 3)
        self.diag_plus = (7, 6, 5, 4)

    def forward(self, audio: torch.Tensor) -> torch.Tensor:
        """audio: (B, 8, L) -> features: (B, 18, T_frames, 64)."""
        if audio.shape[-1] > WINDOW_SAMPLES:
            audio = audio[:, :, -WINDOW_SAMPLES:]
        b, m, length = audio.shape
        rms = audio.square().mean(dim=(1, 2), keepdim=True).clamp(min=1e-10).sqrt()
        norm_audio = audio / rms

        flat = norm_audio.reshape(b * m, length)
        stft = torch.stft(
            flat,
            n_fft=N_FFT,
            hop_length=HOP_LENGTH,
            win_length=WIN_LENGTH,
            window=self.window,
            center=True,
            return_complex=True,
        )  # (B*8, 257, T_raw)
        t_frames = (stft.shape[-1] // 4) * 4
        stft = stft[:, :, :t_frames].reshape(b, m, N_FFT // 2 + 1, t_frames).permute(0, 1, 3, 2)  # (B, 8, T, 257)

        # 1) Acoustic Content: Omni Log-Mel + Local Harmonic Peakiness Contrast
        power = stft.real.square() + stft.imag.square()  # (B, 8, T, 257)
        mean_power = power.mean(dim=1)                    # (B, T, 257)
        log_mel = torch.log(torch.matmul(mean_power, self.mel_fb).clamp(min=1e-8))  # (B, T, 64)
        mel_mean = log_mel.mean(dim=(1, 2), keepdim=True)
        mel_std = log_mel.std(dim=(1, 2), keepdim=True).clamp(min=1e-4)
        log_mel_norm = (log_mel - mel_mean) / mel_std

        smooth_mel = F.avg_pool1d(log_mel_norm.reshape(b * t_frames, 1, N_MELS), kernel_size=5, stride=1, padding=2).reshape(b, t_frames, N_MELS)
        harmonic_contrast = (log_mel_norm - smooth_mel) * 2.0

        # 2) Orthogonal X/Y/Z cross-spectra (averaged across 4 parallel cube edges each)
        gx = (stft[:, self.x_plus] * stft[:, self.x_minus].conj()).mean(dim=1)  # (B, T, 257)
        gy = (stft[:, self.y_plus] * stft[:, self.y_minus].conj()).mean(dim=1)
        gz = (stft[:, self.z_plus] * stft[:, self.z_minus].conj()).mean(dim=1)

        # SALSA-Lite normalized unit-direction estimates projected onto 64 Mel bands
        ux_mel = torch.matmul((torch.angle(gx) * self.salsa_scale).clamp(-1.2, 1.2), self.mel_fb)
        uy_mel = torch.matmul((torch.angle(gy) * self.salsa_scale).clamp(-1.2, 1.2), self.mel_fb)
        uz_mel = torch.matmul((torch.angle(gz) * self.salsa_scale).clamp(-1.2, 1.2), self.mel_fb)

        # Coherence-weighted PHAT cos/sin (distinguishes coherent directional source from diffuse wind)
        denom_x = (power[:, self.x_plus].mean(1) * power[:, self.x_minus].mean(1)).clamp(min=1e-12).sqrt()
        denom_y = (power[:, self.y_plus].mean(1) * power[:, self.y_minus].mean(1)).clamp(min=1e-12).sqrt()
        denom_z = (power[:, self.z_plus].mean(1) * power[:, self.z_minus].mean(1)).clamp(min=1e-12).sqrt()

        coh_x = gx / denom_x
        coh_y = gy / denom_y
        coh_z = gz / denom_z

        cx_re, cx_im = torch.matmul(coh_x.real, self.mel_fb), torch.matmul(coh_x.imag, self.mel_fb)
        cy_re, cy_im = torch.matmul(coh_y.real, self.mel_fb), torch.matmul(coh_y.imag, self.mel_fb)
        cz_re, cz_im = torch.matmul(coh_z.real, self.mel_fb), torch.matmul(coh_z.imag, self.mel_fb)

        # 3) Wideband sub-sample GCC-PHAT over 3 orthogonal axes + 4 space diagonals
        def _gcc(cross: torch.Tensor) -> torch.Tensor:
            phat = cross / (cross.abs() + 1e-8)
            return torch.matmul(phat.real, self.gcc_cos) - torch.matmul(phat.imag, self.gcc_sin)

        gcc_list = [_gcc(gx), _gcc(gy), _gcc(gz)]
        for i_p, i_m in zip(self.diag_plus, self.diag_minus):
            gcc_list.append(_gcc(stft[:, i_p] * stft[:, i_m].conj()))

        feats = torch.stack(
            [
                log_mel_norm,
                harmonic_contrast,
                ux_mel,
                uy_mel,
                uz_mel,
                cx_re,
                cx_im,
                cy_re,
                cy_im,
                cz_re,
                cz_im,
                *gcc_list,
            ],
            dim=1,
        )  # (B, 18, T, 64)
        return feats


class ChannelSE2d(nn.Module):
    def __init__(self, channels: int, reduction: int = 4) -> None:
        super().__init__()
        mid = max(8, channels // reduction)
        self.net = nn.Sequential(
            nn.AdaptiveAvgPool2d(1),
            nn.Flatten(),
            nn.Linear(channels, mid),
            nn.SiLU(),
            nn.Linear(mid, channels),
            nn.Sigmoid(),
        )

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return x * self.net(x).unsqueeze(-1).unsqueeze(-1)


class DSConv2dStemBlock(nn.Module):
    def __init__(self, in_ch: int, out_ch: int, kernel: tuple[int, int], stride: tuple[int, int]) -> None:
        super().__init__()
        pad = (kernel[0] // 2, kernel[1] // 2)
        self.pw_in = nn.Conv2d(in_ch, out_ch, kernel_size=1, bias=False)
        self.bn1 = nn.BatchNorm2d(out_ch)
        self.dw = nn.Conv2d(out_ch, out_ch, kernel_size=kernel, stride=stride, padding=pad, groups=out_ch, bias=False)
        self.bn2 = nn.BatchNorm2d(out_ch)
        self.pw_out = nn.Conv2d(out_ch, out_ch, kernel_size=1, bias=False)
        self.bn3 = nn.BatchNorm2d(out_ch)
        self.se = ChannelSE2d(out_ch)
        self.act = nn.SiLU()
        self.short = nn.Sequential(
            nn.Conv2d(in_ch, out_ch, kernel_size=1, stride=stride, bias=False),
            nn.BatchNorm2d(out_ch),
        )

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        h = self.act(self.bn1(self.pw_in(x)))
        h = self.act(self.bn2(self.dw(h)))
        h = self.se(self.bn3(self.pw_out(h)))
        return self.act(h + self.short(x))


class AxialFrequencyAttention(nn.Module):
    """Frequency-axis Multi-Head Self-Attention + position-preserving depthwise frequency collapse."""

    def __init__(self, channels: int = 96, freq_bins: int = 16, out_dim: int = 128, heads: int = 4) -> None:
        super().__init__()
        self.freq_pos = nn.Parameter(torch.randn(1, freq_bins, channels) * 0.02)
        self.norm = nn.LayerNorm(channels)
        self.attn = nn.MultiheadAttention(channels, num_heads=heads, dropout=0.05, batch_first=True)
        # Depthwise kernel over all freq_bins preserves exact lag/frequency-band indices!
        self.dw_collapse = nn.Conv2d(channels, channels, kernel_size=(1, freq_bins), groups=channels, bias=False)
        self.proj = nn.Sequential(
            nn.LayerNorm(channels * 2),
            nn.Linear(channels * 2, out_dim),
            nn.SiLU(),
        )

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        # x: (B, C, T, F)
        b, c, t, f = x.shape
        seq = x.permute(0, 2, 3, 1).reshape(b * t, f, c) + self.freq_pos
        normed = self.norm(seq)
        attn_out, _ = self.attn(normed, normed, normed, need_weights=False)
        seq = seq + attn_out
        x_att = seq.reshape(b, t, f, c).permute(0, 3, 1, 2)  # (B, C, T, F)
        pos_preserved = self.dw_collapse(x_att).squeeze(-1).permute(0, 2, 1)  # (B, T, C)
        mean_pooled = x_att.mean(dim=-1).permute(0, 2, 1)                     # (B, T, C)
        return self.proj(torch.cat([pos_preserved, mean_pooled], dim=-1))     # (B, T, out_dim)


class DSConformerConvModule(nn.Module):
    """Depthwise Separable 1D Convolution module with GLU gating and Channel SE."""

    def __init__(self, dim: int, kernel_size: int = 11, dropout: float = 0.1) -> None:
        super().__init__()
        self.norm = nn.LayerNorm(dim)
        self.pw_in = nn.Conv1d(dim, dim * 2, kernel_size=1)
        self.dw = nn.Conv1d(dim, dim, kernel_size=kernel_size, padding=kernel_size // 2, groups=dim, bias=False)
        self.bn = nn.BatchNorm1d(dim)
        self.se = nn.Sequential(
            nn.AdaptiveAvgPool1d(1),
            nn.Flatten(),
            nn.Linear(dim, max(8, dim // 4)),
            nn.SiLU(),
            nn.Linear(max(8, dim // 4), dim),
            nn.Sigmoid(),
        )
        self.pw_out = nn.Conv1d(dim, dim, kernel_size=1)
        self.drop = nn.Dropout(dropout)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        # x: (B, T, D)
        h = self.norm(x).transpose(1, 2)  # (B, D, T)
        h = F.glu(self.pw_in(h), dim=1)   # (B, D, T)
        h = F.silu(self.bn(self.dw(h)))
        h = h * self.se(h).unsqueeze(-1)
        h = self.drop(self.pw_out(h)).transpose(1, 2)
        return h


class DepthwiseSeparableConformerBlock(nn.Module):
    """Macaron-style Conformer block: 0.5*FFN + Temporal MHSA + DS-Conv1D-SE + 0.5*FFN."""

    def __init__(self, dim: int = 128, heads: int = 4, conv_kernel: int = 11, ffn_mult: int = 2, dropout: float = 0.1) -> None:
        super().__init__()
        inner = dim * ffn_mult
        self.ffn1 = nn.Sequential(
            nn.LayerNorm(dim),
            nn.Linear(dim, inner),
            nn.SiLU(),
            nn.Dropout(dropout),
            nn.Linear(inner, dim),
            nn.Dropout(dropout),
        )
        self.attn_norm = nn.LayerNorm(dim)
        self.attn = nn.MultiheadAttention(dim, num_heads=heads, dropout=dropout, batch_first=True)
        self.attn_drop = nn.Dropout(dropout)
        self.conv_mod = DSConformerConvModule(dim, kernel_size=conv_kernel, dropout=dropout)
        self.ffn2 = nn.Sequential(
            nn.LayerNorm(dim),
            nn.Linear(dim, inner),
            nn.SiLU(),
            nn.Dropout(dropout),
            nn.Linear(inner, dim),
            nn.Dropout(dropout),
        )
        self.final_norm = nn.LayerNorm(dim)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        x = x + 0.5 * self.ffn1(x)
        h = self.attn_norm(x)
        attn_out, _ = self.attn(h, h, h, need_weights=False)
        x = x + self.attn_drop(attn_out)
        x = x + self.conv_mod(x)
        x = x + 0.5 * self.ffn2(x)
        return self.final_norm(x)


class AeroSeldConformer(nn.Module):
    """Lightweight Conformer + Multi-ACCDOA network for real-time 7-node 8-ch SELD."""

    def __init__(self, dim: int = 96, num_blocks: int = 3, num_tracks: int = NUM_TRACKS, num_classes: int = NUM_CLASSES) -> None:
        super().__init__()
        self.num_tracks = num_tracks
        self.num_classes = num_classes
        self.features = AeroSeldFeatureExtractor()
        self.stem = nn.Sequential(
            DSConv2dStemBlock(18, 64, kernel=(5, 3), stride=(2, 2)),
            DSConv2dStemBlock(64, 96, kernel=(3, 3), stride=(2, 2)),
        )
        self.freq_attn = AxialFrequencyAttention(channels=96, freq_bins=16, out_dim=dim, heads=4)
        self.time_pos = nn.Parameter(torch.randn(1, 64, dim) * 0.02)
        self.blocks = nn.ModuleList(
            [DepthwiseSeparableConformerBlock(dim=dim, heads=4, conv_kernel=11, ffn_mult=2, dropout=0.08) for _ in range(num_blocks)]
        )
        # Multi-ACCDOA head: per (track, class), predict unnormalized 3D vector + activity logit -> bounded ||v||_2 in (0, 1)
        self.head = nn.Sequential(
            nn.Linear(dim, dim),
            nn.SiLU(),
            nn.Linear(dim, num_tracks * num_classes * 4),
        )

    def forward(self, audio: torch.Tensor) -> torch.Tensor:
        """Return Multi-ACCDOA tensor of shape (B, T_out, N_tracks, C_classes, 3)."""
        feat = self.features(audio)          # (B, 18, 128, 64)
        h = self.stem(feat)                  # (B, 96, 32, 16)
        seq = self.freq_attn(h)              # (B, 32, D)
        seq = seq + self.time_pos[:, : seq.shape[1], :]
        for blk in self.blocks:
            seq = blk(seq)
        raw = self.head(seq).view(seq.shape[0], seq.shape[1], self.num_tracks, self.num_classes, 4)
        vec_raw = raw[..., :3]
        act_prob = torch.sigmoid(raw[..., 3:4])
        unit_dir = vec_raw / vec_raw.norm(dim=-1, keepdim=True).clamp(min=1e-7)
        return act_prob * unit_dir


# ---------------------------------------------------------------------------
# ADPIT Multi-ACCDOA Loss & Multi-Condition Physical Scene Simulator
# ---------------------------------------------------------------------------

def adpit_multi_accdoa_loss(pred: torch.Tensor, target: torch.Tensor) -> torch.Tensor:
    """Auxiliary Duplicating Permutation-Invariant Training (ADPIT) MSE + active cosine DOA loss.

    pred:   (B, T, N=2, C=4, 3)
    target: (B, T, N=2, C=4, 3)  (Track 0 & Track 1 ground-truth ACCDOA vectors per class)
    """
    # For N=2 tracks per class: compare identity permutation (0,1) vs swapped (1,0), plus auxiliary duplication
    t0, t1 = target[:, :, 0], target[:, :, 1]  # each (B, T, C, 3)
    p0, p1 = pred[:, :, 0], pred[:, :, 1]

    act0 = (t0.norm(dim=-1, keepdim=True) > 0.5).float()
    act1 = (t1.norm(dim=-1, keepdim=True) > 0.5).float()
    single_only0 = act0 * (1.0 - act1)

    # When only track 0 is active for class c, ADPIT duplicates t0 across one slot or keeps second slot zero:
    # Standard 2-track PIT per (B, T, C):
    loss_id = (p0 - t0).square().mean(dim=-1) + (p1 - t1).square().mean(dim=-1)
    loss_sw = (p0 - t1).square().mean(dim=-1) + (p1 - t0).square().mean(dim=-1)
    pit_mse = torch.minimum(loss_id, loss_sw).mean()

    # Auxiliary angular + norm supervision on primary track matching
    use_sw = (loss_sw < loss_id).unsqueeze(-1)
    matched_t0 = torch.where(use_sw, t1, t0)
    matched_t1 = torch.where(use_sw, t0, t1)

    p0_norm = p0.norm(dim=-1).clamp(1e-5, 1.0 - 1e-5)
    t0_act = (matched_t0.norm(dim=-1) > 0.5).float()
    p1_norm = p1.norm(dim=-1).clamp(1e-5, 1.0 - 1e-5)
    t1_act = (matched_t1.norm(dim=-1) > 0.5).float()
    norm_bce = F.binary_cross_entropy(p0_norm, t0_act) + F.binary_cross_entropy(p1_norm, t1_act)

    # Cosine direction loss on active entries
    cos0 = (F.normalize(p0, dim=-1) * F.normalize(matched_t0, dim=-1)).sum(dim=-1)
    ang_loss0 = ((1.0 - cos0) * t0_act).sum() / t0_act.sum().clamp(min=1.0)

    cos1 = (F.normalize(p1, dim=-1) * F.normalize(matched_t1, dim=-1)).sum(dim=-1)
    ang_loss1 = ((1.0 - cos1) * t1_act).sum() / t1_act.sum().clamp(min=1.0)

    _ = single_only0  # documented track mask
    return 2.5 * pit_mse + 0.45 * norm_bce + 0.35 * (ang_loss0 + 0.5 * ang_loss1)


def _propagate_cube_batch(
    mono: torch.Tensor,
    pos_start: torch.Tensor,
    pos_end: torch.Tensor,
    refl_gain: torch.Tensor,
    ground_offset_z: torch.Tensor,
    mics_gpu: torch.Tensor,
) -> torch.Tensor:
    """Propagate moving mono source to 8-mic cube array with fractional delays, Doppler & 1st-order ground reflection.

    mono:      (B, L + PAD)
    pos_start: (B, 3) in meters relative to array center
    pos_end:   (B, 3) in meters relative to array center
    Returns:   (B, 8, L)
    """
    b, total_len = mono.shape
    pad = total_len - WINDOW_SAMPLES
    frac = torch.linspace(0.0, 1.0, WINDOW_SAMPLES, device=mono.device, dtype=torch.float32)  # (L,)

    # Direct path: (B, 8, L)
    p_s = pos_start[:, None, :] - mics_gpu[None, :, :]  # (B, 8, 3)
    p_e = pos_end[:, None, :] - mics_gpu[None, :, :]
    d_s = p_s.norm(dim=-1, keepdim=True)                # (B, 8, 1)
    d_e = p_e.norm(dim=-1, keepdim=True)
    d_mid = 0.5 * (pos_start.norm(dim=-1) + pos_end.norm(dim=-1))[:, None, None].clamp(min=1.0)
    dist_direct = d_s + (d_e - d_s) * frac[None, None, :]

    base_idx = (pad // 2) + torch.arange(WINDOW_SAMPLES, device=mono.device, dtype=torch.float32)[None, None, :]

    def _interp_delay(dist: torch.Tensor) -> torch.Tensor:
        read_pos = (base_idx - (dist - d_mid) * (SR / SPEED_OF_SOUND)).clamp(0.0, total_len - 2.001)
        idx0 = read_pos.long()
        alpha = read_pos - idx0.float()
        expanded = mono[:, None, :].expand(b, 8, total_len)
        s0 = expanded.gather(-1, idx0)
        s1 = expanded.gather(-1, idx0 + 1)
        return (s0 + alpha * (s1 - s0)) * (d_mid / dist.clamp(min=1.0))

    sig = _interp_delay(dist_direct)

    # 1st-order ground image reflection (reflect source across z = ground_offset_z below the array)
    img_s = pos_start.clone()
    img_e = pos_end.clone()
    img_s[:, 2] = 2.0 * ground_offset_z - pos_start[:, 2]
    img_e[:, 2] = 2.0 * ground_offset_z - pos_end[:, 2]

    ip_s = img_s[:, None, :] - mics_gpu[None, :, :]
    ip_e = img_e[:, None, :] - mics_gpu[None, :, :]
    id_s = ip_s.norm(dim=-1, keepdim=True)
    id_e = ip_e.norm(dim=-1, keepdim=True)
    dist_img = id_s + (id_e - id_s) * frac[None, None, :]

    # Extra path delay relative to d_mid (truncated safely inside pad//2 if huge)
    sig_refl = _interp_delay(dist_img)
    return sig + refl_gain[:, None, None] * sig_refl


def generate_training_batch(
    gen: torch.Generator,
    batch_per_class: int,
    device: torch.device,
    mics_gpu: torch.Tensor,
    wav_pool=None,
) -> tuple[torch.Tensor, torch.Tensor]:
    """Generate balanced 4-class + overlapping multi-source 8-channel scenes on GPU."""
    pad = 2400
    total_len = WINDOW_SAMPLES + pad
    dur = WINDOW_SAMPLES / SR
    t_out = 32
    frame_frac = torch.linspace(0.02, 0.98, t_out, device=device, dtype=torch.float32)  # (32,)

    audios = []
    targets = []

    for c_idx in range(NUM_CLASSES):
        b = batch_per_class
        mono = synthesize_class_batch(c_idx, gen, b, total_len, device)

        clips = tuple((wav_pool or {}).get(CLASS_NAMES[c_idx], {}).values())
        if clips:
            for row in range(0, b, 2):
                clip = clips[int(torch.randint(len(clips), (), generator=gen, device=device))]
                start = int(torch.randint(len(clip), (), generator=gen, device=device))
                mono[row] = torch.from_numpy(wav_samples(clip, start, total_len)).to(device)
        # Sample 3D range (25..1350 m), full 360 azimuth, elevation (-28..+72 deg for ridge/valley geometry)
        az = 2.0 * math.pi * torch.rand((b,), generator=gen, device=device)
        el = torch.deg2rad(-28.0 + 100.0 * torch.rand((b,), generator=gen, device=device))
        rng_m = torch.exp(math.log(25.0) + (math.log(1350.0) - math.log(25.0)) * torch.rand((b,), generator=gen, device=device))

        ux = torch.cos(el) * torch.cos(az)
        uy = torch.cos(el) * torch.sin(az)
        uz = torch.sin(el)
        pos_mid = torch.stack([ux, uy, uz], dim=-1) * rng_m.unsqueeze(-1)

        speed = (40.0 * torch.rand((b,), generator=gen, device=device)) if c_idx != CLUTTER_CLASS_INDEX else (8.0 * torch.rand((b,), generator=gen, device=device))
        v_az = 2.0 * math.pi * torch.rand((b,), generator=gen, device=device)
        vel = torch.stack([speed * torch.cos(v_az), speed * torch.sin(v_az), 4.0 * (torch.rand((b,), generator=gen, device=device) - 0.5)], dim=-1)

        pos_s = pos_mid - 0.5 * dur * vel
        pos_e = pos_mid + 0.5 * dur * vel

        # Mast sits 8.3 m above local ground (or up to 45 m ridge drop); reflection coefficient 0..0.55
        ground_z = -(5.0 + 25.0 * torch.rand((b,), generator=gen, device=device))
        has_refl = (torch.rand((b,), generator=gen, device=device) < 0.78).float()
        refl_g = has_refl * (0.15 + 0.42 * torch.rand((b,), generator=gen, device=device)) * (pos_mid[:, 2] > ground_z).float()

        spatial = _propagate_cube_batch(mono, pos_s, pos_e, refl_g, ground_z, mics_gpu)
        spatial = spatial / spatial.square().mean(dim=(1, 2), keepdim=True).clamp(min=1e-10).sqrt()

        # For 25% of Ambient_Clutter scenes, replace coherent directional clutter with diffuse 8-ch windstorm
        if c_idx == CLUTTER_CLASS_INDEX:
            diffuse_mask = (torch.rand((b,), generator=gen, device=device) < 0.25)
            if diffuse_mask.any():
                n_diff = int(diffuse_mask.sum().item())
                indep = synthesize_class_batch(CLUTTER_CLASS_INDEX, gen, n_diff * 8, WINDOW_SAMPLES, device).view(
                    n_diff, 8, WINDOW_SAMPLES
                )
                indep = indep / indep.square().mean(dim=(1, 2), keepdim=True).clamp(min=1e-10).sqrt()
                spatial[diffuse_mask] = 0.35 * spatial[diffuse_mask] + 0.90 * indep

        # Add ambient uncorrelated + low-freq sensor/wind background noise at SNR in [-8 dB, +30 dB]
        snr_db = -8.0 + 38.0 * torch.rand((b,), generator=gen, device=device)
        bg = torch.randn_like(spatial)
        # Mix white sensor floor (like fob_doa) + colored mountain breeze
        bg = bg / bg.square().mean(dim=(1, 2), keepdim=True).clamp(min=1e-10).sqrt()
        noise_scale = (10.0 ** (-snr_db / 20.0))[:, None, None]
        mix = spatial + noise_scale * bg

        # Build Multi-ACCDOA ground truth: (B, T=32, N=2, C=4, 3)
        tgt = torch.zeros((b, t_out, NUM_TRACKS, NUM_CLASSES, 3), device=device, dtype=torch.float32)
        pos_t = pos_s[:, None, :] + (pos_e - pos_s)[:, None, :] * frame_frac[None, :, None]  # (B, 32, 3)
        dir_t = pos_t / pos_t.norm(dim=-1, keepdim=True).clamp(min=1e-6)
        tgt[:, :, 0, c_idx, :] = dir_t

        # For 22% of aircraft scenes, add a simultaneous secondary clutter source (Multi-ACCDOA dual active classes!)
        if c_idx in AIRCRAFT_CLASS_INDICES:
            ov_mask = torch.rand((b,), generator=gen, device=device) < 0.22
            if ov_mask.any():
                n_ov = int(ov_mask.sum().item())
                c_mono = synthesize_class_batch(CLUTTER_CLASS_INDEX, gen, n_ov, total_len, device)
                c_az = 2.0 * math.pi * torch.rand((n_ov,), generator=gen, device=device)
                c_el = torch.deg2rad(-10.0 + 55.0 * torch.rand((n_ov,), generator=gen, device=device))
                c_dir = torch.stack([torch.cos(c_el) * torch.cos(c_az), torch.cos(c_el) * torch.sin(c_az), torch.sin(c_el)], dim=-1)
                c_pos = c_dir * 60.0
                c_sig = _propagate_cube_batch(c_mono, c_pos, c_pos, torch.zeros((n_ov,), device=device), torch.full((n_ov,), -8.3, device=device), mics_gpu)
                c_sig = c_sig / c_sig.square().mean(dim=(1, 2), keepdim=True).clamp(min=1e-10).sqrt()
                sir_scale = (10.0 ** ((-3.0 - 9.0 * torch.rand((n_ov,), generator=gen, device=device)) / 20.0))[:, None, None]
                mix[ov_mask] = mix[ov_mask] + sir_scale * c_sig
                tgt[ov_mask, :, 0, CLUTTER_CLASS_INDEX, :] = c_dir[:, None, :]

        mix = mix / mix.square().mean(dim=(1, 2), keepdim=True).clamp(min=1e-10).sqrt()
        audios.append(mix)
        targets.append(tgt)

    return torch.cat(audios, dim=0), torch.cat(targets, dim=0)


# ---------------------------------------------------------------------------
# Real-Time Batched Inference Helper for 7-Node Distributed Fusion Server
# ---------------------------------------------------------------------------

@torch.inference_mode()
def infer_multi_accdoa(
    model: AeroSeldConformer,
    audio_batch: np.ndarray | torch.Tensor,
    *,
    recent_frames: int = 8,
    device: str | torch.device = "cpu",
) -> list[dict]:
    """Run batched Conformer + Multi-ACCDOA inference on N arrays of shape (N, 8, samples).

    Uses full 1.28 s window for class identification and recent_frames (0.32 s) for low-latency DOA.
    """
    if isinstance(audio_batch, np.ndarray):
        x = torch.from_numpy(np.ascontiguousarray(audio_batch, dtype=np.float32)).to(device)
    else:
        x = audio_batch.to(device, dtype=torch.float32)

    accdoa = model(x)  # (N, T=32, Tracks=2, Classes=4, 3)
    norms = accdoa.norm(dim=-1)  # (N, 32, 2, 4)

    # Best track activity per frame & class, averaged over full window for robust content classification
    class_probs_time = norms.max(dim=2).values         # (N, 32, 4)
    class_scores = class_probs_time[:, -16:, :].mean(dim=1)  # (N, 4) recent 0.64 s content window

    # Low-latency DOA vector per class from the latest recent_frames (0.32 s) weighted by track activity
    recent_vec = accdoa[:, -recent_frames:, :, :, :]   # (N, R, 2, 4, 3)
    recent_w = norms[:, -recent_frames:, :, :, None]   # (N, R, 2, 4, 1)
    class_vecs = (recent_vec * recent_w).sum(dim=(1, 2)) / recent_w.sum(dim=(1, 2)).clamp(min=1e-6)  # (N, 4, 3)

    scores_np = class_scores.cpu().numpy()
    vecs_np = class_vecs.cpu().numpy()

    outputs: list[dict] = []
    for i in range(len(scores_np)):
        sc = scores_np[i]
        top_idx = int(np.argmax(sc))
        top_class = CLASS_NAMES[top_idx]
        top_conf = float(np.clip(sc[top_idx], 0.0, 1.0))

        air_idx = int(np.argmax(sc[:3]))
        air_class = CLASS_NAMES[air_idx]
        air_conf = float(np.clip(sc[air_idx], 0.0, 1.0))
        clutter_conf = float(np.clip(sc[CLUTTER_CLASS_INDEX], 0.0, 1.0))

        per_class_doa: dict[str, tuple[float, float]] = {}
        for c_i, c_name in enumerate(CLASS_NAMES):
            vx, vy, vz = map(float, vecs_np[i, c_i])
            mag = math.sqrt(vx * vx + vy * vy + vz * vz)
            if mag < 1e-6:
                per_class_doa[c_name] = (0.0, 0.0)
            else:
                az = math.degrees(math.atan2(vy, vx)) % 360.0
                el = math.degrees(math.atan2(vz, math.hypot(vx, vy)))
                per_class_doa[c_name] = (0.0 if az >= 360.0 else az, float(np.clip(el, -90.0, 90.0)))

        az_best, el_best = per_class_doa[top_class]
        outputs.append(
            {
                "predicted_class": top_class,
                "hud_label": HUD_SHORT_LABELS[top_class],
                "class_confidence": top_conf,
                "is_clutter": top_idx == CLUTTER_CLASS_INDEX,
                "aircraft_class": air_class,
                "aircraft_confidence": air_conf,
                "clutter_confidence": clutter_conf,
                "class_scores": {CLASS_NAMES[k]: float(sc[k]) for k in range(NUM_CLASSES)},
                "azimuth_deg": az_best,
                "elevation_deg": el_best,
                "class_doa_deg": per_class_doa,
            }
        )
    return outputs


def evaluate_model(model: AeroSeldConformer, device: torch.device, num_batches: int = 25, batch_per_class: int = 16) -> dict:
    model.eval()
    mics_gpu = torch.from_numpy(CUBE_MICS_M).to(device)
    gen = torch.Generator(device=device).manual_seed(20261230)

    confusion = np.zeros((NUM_CLASSES, NUM_CLASSES), dtype=np.int64)
    doa_errors_by_class: dict[str, list[float]] = {name: [] for name in CLASS_NAMES}

    with torch.inference_mode():
        for _ in range(num_batches):
            audio, tgt = generate_training_batch(gen, batch_per_class, device, mics_gpu)
            preds = infer_multi_accdoa(model, audio, device=device)
            # True primary class is the class on track 0 at the final frame with largest norm
            # (Note: overlapping scenes have both aircraft & clutter active; primary generated class is block index)
            for idx, pred in enumerate(preds):
                true_c = idx // batch_per_class
                # If aircraft + overlapping clutter scene, check top primary vs clutter appropriately
                pred_c = CLASS_NAMES.index(pred["predicted_class"])
                if true_c in AIRCRAFT_CLASS_INDICES and float(tgt[idx, -1, 0, CLUTTER_CLASS_INDEX].norm().item()) > 0.5:
                    # Dual-source scene: aircraft slot itself should exceed 0.5 activity
                    if pred["class_scores"][CLASS_NAMES[true_c]] >= 0.50:
                        pred_c = true_c
                confusion[true_c, pred_c] += 1

                true_vec = tgt[idx, -4:, 0, true_c, :].mean(dim=0).cpu().numpy()
                true_norm = np.linalg.norm(true_vec)
                if true_norm > 0.5:
                    true_u = true_vec / true_norm
                    az_deg, el_deg = pred["class_doa_deg"][CLASS_NAMES[true_c]]
                    az_r, el_r = math.radians(az_deg), math.radians(el_deg)
                    pred_u = np.array([math.cos(el_r) * math.cos(az_r), math.cos(el_r) * math.sin(az_r), math.sin(el_r)])
                    err_deg = math.degrees(math.acos(float(np.clip(np.dot(true_u, pred_u), -1.0, 1.0))))
                    doa_errors_by_class[CLASS_NAMES[true_c]].append(err_deg)

    per_class_acc = {}
    per_class_doa = {}
    for c_i, name in enumerate(CLASS_NAMES):
        total = int(confusion[c_i].sum())
        per_class_acc[name] = round(float(confusion[c_i, c_i] / max(total, 1)) * 100.0, 2)
        errs = doa_errors_by_class[name]
        per_class_doa[name] = {
            "median_deg": round(float(np.median(errs)), 2) if errs else None,
            "p90_deg": round(float(np.percentile(errs, 90)), 2) if errs else None,
        }

    overall_acc = round(float(np.trace(confusion) / max(int(confusion.sum()), 1)) * 100.0, 2)
    clutter_recall = per_class_acc["Ambient_Clutter"]
    aircraft_false_reject = round(
        float(confusion[:3, CLUTTER_CLASS_INDEX].sum() / max(int(confusion[:3, :].sum()), 1)) * 100.0, 2
    )
    all_air_doa = [e for k in CLASS_NAMES[:3] for e in doa_errors_by_class[k]]

    return {
        "overall_accuracy_pct": overall_acc,
        "clutter_rejection_rate_pct": clutter_recall,
        "aircraft_false_rejection_pct": aircraft_false_reject,
        "aircraft_doa_median_deg": round(float(np.median(all_air_doa)), 2),
        "aircraft_doa_p90_deg": round(float(np.percentile(all_air_doa, 90)), 2),
        "per_class_accuracy_pct": per_class_acc,
        "per_class_doa_deg": per_class_doa,
        "confusion_matrix": confusion.tolist(),
    }


def load_pretrained_conformer(checkpoint: Path = DEFAULT_CHECKPOINT, device: str | torch.device = "cpu") -> AeroSeldConformer:
    model = AeroSeldConformer().to(device)
    payload = torch.load(checkpoint, map_location=device, weights_only=True)
    state = payload["state_dict"] if isinstance(payload, dict) and "state_dict" in payload else payload
    model.load_state_dict(state)
    model.eval()
    return model


def train_and_save(
    output_path: Path = DEFAULT_CHECKPOINT,
    steps: int = 750,
    batch_per_class: int = 16,
    lr: float = 1.8e-3,
    resume: Path | None = None,
    wav_dir: Path | None = None,
) -> dict:
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    if device.type == "cpu":
        torch.set_num_threads(min(6, torch.get_num_threads()))
    torch.manual_seed(42)
    pool = None
    if wav_dir is not None:
        pool = {name: {key: clip for key, clip in clips.items() if key not in WAV_HOLDOUT}
                for name, clips in load_wav_pool(wav_dir).items()}
        if not any(pool.values()):
            raise ValueError("No training WAV files in the audio pool")
    model = load_pretrained_conformer(resume, device=device) if resume else AeroSeldConformer().to(device)
    n_params = sum(p.numel() for p in model.parameters())
    print(f"Training AeroSeldConformer ({n_params:,} params) on {device} for {steps} steps...")

    opt = torch.optim.AdamW(model.parameters(), lr=lr, weight_decay=1e-4)
    sched = torch.optim.lr_scheduler.CosineAnnealingLR(opt, T_max=steps, eta_min=min(1e-4, lr / 3))
    mics_gpu = torch.from_numpy(CUBE_MICS_M).to(device)
    gen = torch.Generator(device=device).manual_seed(1337)

    t0 = time.perf_counter()
    running_loss = 0.0
    model.train()
    for step in range(1, steps + 1):
        audio, tgt = generate_training_batch(gen, batch_per_class, device, mics_gpu, pool)
        pred = model(audio)
        loss = adpit_multi_accdoa_loss(pred, tgt)
        opt.zero_grad(set_to_none=True)
        loss.backward()
        nn.utils.clip_grad_norm_(model.parameters(), 2.0)
        opt.step()
        sched.step()
        running_loss += float(loss.item())

        if step % 100 == 0 or step == steps:
            denom = 100 if step % 100 == 0 else (step % 100)
            avg_loss = running_loss / denom
            running_loss = 0.0
            print(f"  step {step:4d}/{steps} | loss={avg_loss:.4f} | elapsed={time.perf_counter() - t0:.1f}s", flush=True)

    metrics = evaluate_model(model, device=device, num_batches=8 if pool else 30, batch_per_class=8 if pool else 16)
    if pool is not None:
        metrics["training_wavs"] = {name: sorted(clips) for name, clips in pool.items()}
    metrics["num_parameters"] = n_params
    metrics["train_steps"] = steps
    metrics["train_seconds"] = round(time.perf_counter() - t0, 2)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    cpu_state = {k: v.detach().cpu() for k, v in model.state_dict().items()}
    torch.save(
        {
            "arch": "AeroSeldConformer_MultiACCDOA_v1",
            "class_names": list(CLASS_NAMES),
            "window_samples": WINDOW_SAMPLES,
            "sr": SR,
            "state_dict": cpu_state,
            "val_metrics": metrics,
        },
        output_path,
    )
    metrics_path = output_path.with_suffix(".metrics.json")
    metrics_path.write_text(json.dumps(metrics, indent=2), encoding="utf-8")
    print("Saved checkpoint:", output_path)
    print(json.dumps(metrics, indent=2))
    return metrics


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--train", action="store_true", help="Train and save Conformer + Multi-ACCDOA checkpoint")
    parser.add_argument("--steps", type=int, default=750)
    parser.add_argument("--batch-per-class", type=int, default=16)
    parser.add_argument("--out", type=Path, default=DEFAULT_CHECKPOINT)
    parser.add_argument("--adapt", type=Path, help="Fine-tune this checkpoint using synthetic and WAV scenes")
    parser.add_argument("--lr", type=float)
    parser.add_argument("--wav-dir", type=Path, default=DEFAULT_WAV_DIR)
    args = parser.parse_args()
    if args.train or args.adapt:
        train_and_save(output_path=args.out, steps=args.steps, batch_per_class=args.batch_per_class,
                       lr=args.lr if args.lr is not None else (3e-4 if args.adapt else 1.8e-3),
                       resume=args.adapt,
                       wav_dir=args.wav_dir if args.adapt else None)
    else:
        model = load_pretrained_conformer(args.out)
        print(f"Loaded {args.out} ({sum(p.numel() for p in model.parameters()):,} params)")


if __name__ == "__main__":
    main()
