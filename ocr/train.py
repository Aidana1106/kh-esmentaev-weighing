"""Обучение маленькой нейросети для чтения табло (#63) и экспорт весов для браузера.

Модель – свёрточная сеть + CTC: на входе полоса табло 3×32×W, на выходе по W/2 столбцам вероятность
«пусто / 0…9». ~170 тыс. параметров, работает в браузере телефона без интернета.
Обучается только на синтетических кадрах (ocr/synth.py), реальные фото – только для проверки.

    python ocr/train.py --n 40000 --epochs 20     # ~40 мин на 2 CPU
    → kh-weighing/app/static/ocr-model.json, ocr/train_log.json
"""
import argparse
import base64
import json
import random
import time
from multiprocessing import Pool
from pathlib import Path

import numpy as np
import torch
from torch import nn

from common import to_input
from synth import sample

HERE = Path(__file__).resolve().parent
MODEL_JSON_PATH = OUT = HERE.parent / "kh-weighing" / "app" / "static" / "ocr-model.json"
CLASSES = "-0123456789"     # 0 – пусто (blank) для CTC


CH = [3, 24, 48, 64, 96, 96]


class Net(nn.Module):
    def __init__(self):
        super().__init__()
        self.layers = nn.ModuleList([nn.Conv2d(CH[i], CH[i + 1], 3, padding=1) for i in range(4)] + [
            nn.Conv2d(CH[4], CH[5], (2, 3), padding=(0, 1)), nn.Conv2d(CH[5], len(CLASSES), 1)])
        self.bns = nn.ModuleList([nn.BatchNorm2d(c) for c in CH[1:]])   # при экспорте вливаются в свёртки
        self.pools = [(2, 2), (2, 1), (2, 1), (2, 1), None, None]   # по ширине /2: «5000» не сливается в «500»

    def forward(self, x):           # B×3×32×W → B×11×W/2 (логиты)
        last = len(self.layers) - 1
        for i, (conv, pool) in enumerate(zip(self.layers, self.pools)):
            x = conv(x)
            if i < last:
                x = torch.relu(self.bns[i](x))
            if pool:
                x = nn.functional.max_pool2d(x, pool)
        return x[:, :, 0, :]


def make(seed: int):
    rnd = random.Random(seed)
    img, text = sample(rnd)
    return to_input(img), text


def dataset(n: int, seed0: int, procs: int = 2):
    with Pool(procs) as p:
        return p.map(make, range(seed0, seed0 + n), chunksize=200)


def batch(items):
    w = max(x.shape[2] for x, _ in items)
    xb = np.zeros((len(items), 3, 32, w), np.float32)
    for i, (x, _) in enumerate(items):
        xb[i, :, :, : x.shape[2]] = x
    targets = [CLASSES.index(c) for _, t in items for c in t]
    return (torch.from_numpy(xb), torch.tensor(targets), torch.tensor([x.shape[2] // 2 for x, _ in items]),
            torch.tensor([len(t) for _, t in items]))


def decode(logits: np.ndarray) -> tuple[str, float]:
    """Жадное CTC-декодирование: (текст, уверенность).
    Уверенность цифры – наибольшая вероятность на её отрезке столбцов; уверенность ответа – наименьшая из цифр."""
    p = np.exp(logits - logits.max(0))
    p /= p.sum(0)
    best = p.argmax(0)
    out, peaks, prev = [], [], 0
    for t, k in enumerate(best):
        if k != 0 and k != prev:
            out.append(CLASSES[k])
            peaks.append(float(p[k, t]))
        elif k != 0 and k == prev:
            peaks[-1] = max(peaks[-1], float(p[k, t]))
        prev = k
    return "".join(out), (min(peaks) if out else 0.0)


def predict(model: Net, x: np.ndarray) -> tuple[str, float]:
    with torch.no_grad():
        return decode(model(torch.from_numpy(x)[None])[0].numpy())


def export(model: Net, path: Path, meta: dict) -> None:
    layers = []
    for i, (conv, pool) in enumerate(zip(model.layers, model.pools)):
        w = conv.weight.detach().double()
        b = conv.bias.detach().double()
        if i < len(model.bns):                  # BatchNorm → в веса свёртки (браузеру он не нужен)
            bn = model.bns[i]
            k = bn.weight.detach().double() / torch.sqrt(bn.running_var.double() + bn.eps)
            w = w * k[:, None, None, None]
            b = (b - bn.running_mean.double()) * k + bn.bias.detach().double()
        w = w.numpy().astype("<f4")
        b = b.numpy().astype("<f4")
        layers.append({"out": w.shape[0], "in": w.shape[1], "kh": w.shape[2], "kw": w.shape[3],
                       "ph": conv.padding[0], "pw": conv.padding[1], "pool": pool,
                       "w": base64.b64encode(w.tobytes()).decode(), "b": base64.b64encode(b.tobytes()).decode()})
    path.write_text(json.dumps({"classes": CLASSES, "height": 32, "layers": layers, **meta}))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=40000)
    ap.add_argument("--epochs", type=int, default=20)
    ap.add_argument("--val", type=int, default=2000)
    ap.add_argument("--init", help="дообучить с этих весов (model.pt)")
    ap.add_argument("--lr", type=float, default=3e-3)
    a = ap.parse_args()
    torch.manual_seed(7)
    t0 = time.time()
    train = dataset(a.n, 1_000_000)
    val = dataset(a.val, 9_000_000)
    print(f"данные: {len(train)} + {len(val)} за {time.time() - t0:.0f} с", flush=True)

    model = Net()
    if a.init:
        model.load_state_dict(torch.load(a.init))
    opt = torch.optim.Adam(model.parameters(), 2e-3)
    sched = torch.optim.lr_scheduler.OneCycleLR(opt, a.lr, total_steps=a.epochs * (len(train) // 64 + 1))
    ctc = nn.CTCLoss(blank=0, zero_infinity=True)
    log = []
    for ep in range(a.epochs):
        model.train()
        random.Random(ep).shuffle(train)
        # близкие по ширине примеры в один батч – меньше пустого заполнения
        order = sorted(range(len(train)), key=lambda i: train[i][0].shape[2] + random.random() * 24)
        chunks = [order[i:i + 64] for i in range(0, len(order), 64)]
        random.Random(100 + ep).shuffle(chunks)
        tot = 0.0
        for ch in chunks:
            xb, tg, il, tl = batch([train[i] for i in ch])
            lp = model(xb).permute(2, 0, 1).log_softmax(2)
            loss = ctc(lp, tg, il, tl)
            opt.zero_grad()
            loss.backward()
            nn.utils.clip_grad_norm_(model.parameters(), 5)
            opt.step()
            sched.step()
            tot += loss.item() * len(ch)
        model.eval()
        acc = np.mean([predict(model, x)[0] == t for x, t in val])
        log.append({"epoch": ep + 1, "loss": round(tot / len(train), 4), "val_exact": round(float(acc), 4),
                    "sec": round(time.time() - t0)})
        print(log[-1], flush=True)

    params = sum(p.numel() for p in model.parameters())
    export(model, OUT, {"params": params, "trained_on": f"{a.n} синтетических кадров", "val_exact": log[-1]["val_exact"],
                        "date": time.strftime("%Y-%m-%d")})
    torch.save(model.state_dict(), HERE / "model.pt")
    (HERE / "train_log.json").write_text(json.dumps({"params": params, "epochs": log}, ensure_ascii=False, indent=1))
    print(f"параметров {params}, файл {OUT} ({OUT.stat().st_size // 1024} КБ)")


if __name__ == "__main__":
    main()
