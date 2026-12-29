"""8개 마이크 모델을 가상 소리로만 학습한다. 모델 2가지(mask, crnn) x 소리 2가지(plain, field)를 비교할 수 있다."""
import argparse
import time
from pathlib import Path

import torch
from torch import nn
from torch.optim.swa_utils import AveragedModel, get_ema_multi_avg_fn

from evaluate_ddl import OUT, build, predict, report, sessions, turns
from field import NoiseBank, make_field
from scenes import make_scenes
from voices import DATA


def train(name, kind, scenes, steps, batch, device, drones=None, others=None, bank=None, seed=0):
    torch.manual_seed(seed)
    gen = torch.Generator(device).manual_seed(seed + 1)
    home = torch.tensor(turns()[1], dtype=torch.float32, device=device)
    model = build(kind, device).train()
    opt = torch.optim.AdamW(model.parameters(), lr=1e-3)
    schedule = torch.optim.lr_scheduler.OneCycleLR(opt, 1e-3, total_steps=steps)
    # 마지막 순간의 가중치 대신 최근 약 1000스텝의 평균을 쓴다
    average = AveragedModel(model, multi_avg_fn=get_ema_multi_avg_fn(0.999), use_buffers=True)
    start, total, best = time.perf_counter(), 0.0, 0.0
    OUT.mkdir(parents=True, exist_ok=True)
    for step in range(1, steps + 1):
        # 실제 소음을 쓸 때는 한 번은 합성 배경과 DDL 배열로, 한 번은 실제 배경과 그 배열로 학습한다
        noise, mics = bank.draw(batch) if bank and step % 2 else (None, home)
        audio, truth = make_scenes(gen, batch, mics=mics) if scenes == "plain" else make_field(
            gen, batch, mics, drones=drones, others=others, noise=noise)
        with torch.autocast(device, dtype=torch.bfloat16):
            out = model(audio, mics) if kind == "mask" else model(audio)
        loss = model.loss(out, truth) if kind == "mask" else (out - truth).square().sum(-1).mean()
        opt.zero_grad()
        loss.backward()
        nn.utils.clip_grad_norm_(model.parameters(), 1.0)
        opt.step()
        schedule.step()
        average.update_parameters(model)
        total += loss.detach()
        if step % 1000 == 0 or step == steps:
            print(f"{step:>6}/{steps} loss {total.item() / (step % 1000 or 1000):.4f} ({time.perf_counter() - start:.0f}s)", flush=True)
            total = 0.0
            # 가상 소리에 지나치게 맞춰지기 전을 고른다. 시험용 녹음은 보지 않는다
            score = report("dev", {s: predict(average.module, s, device) for s in sessions("dev")})
            if score > best:
                best = score
                torch.save(average.module.state_dict(), OUT / f"{name}.pt")
    print(f"저장된 모델의 개발용 AP {best:.3f}")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("name", help="mask_ 또는 crnn_으로 시작하는 저장 이름")
    p.add_argument("--scenes", choices=("plain", "field"), default="field")
    p.add_argument("--real", action="store_true", help="voices.py가 만든 실제 드론·배경 소리를 절반 섞는다")
    p.add_argument("--noise", type=Path, help="noise_bank.py가 만든 실제 야외 소음 폴더. 절반 섞는다 (mask 전용). HDD면 몇 배 느리니 SSD로 옮겨 쓴다")
    p.add_argument("--steps", type=int, default=5000)
    p.add_argument("--seed", type=int, default=0)
    p.add_argument("--batch", type=int, default=32)
    a = p.parse_args()
    kind = a.name.split("_")[0]
    if kind not in ("mask", "crnn") or min(a.steps, a.batch) < 1 or (a.noise and kind != "mask"):
        p.error("이름은 mask_ 또는 crnn_으로 시작하고, steps와 batch는 1 이상, --noise는 mask에만 쓸 수 있습니다")
    device = "cuda" if torch.cuda.is_available() else "cpu"
    real = [torch.load(DATA / f"{k}.pt", weights_only=True).to(device) for k in ("drones", "others")] if a.real else [None, None]
    train(a.name, kind, a.scenes, a.steps, a.batch, device, *real, NoiseBank(a.noise, device, a.seed) if a.noise else None, a.seed)
