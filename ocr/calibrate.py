"""Порог уверенности нейросети и проверочные данные для браузерной версии (#63).

1) Порог: на проверочных синтетических кадрах (seed 9 000 000+, не те, что в обучении и не те, что в замере)
   берём наименьший порог, при котором уверенных ошибок ≤ 0,5 % всех кадров. Ниже порога приложение
   не подставляет вес, а просит ввести вручную. Порог пишется в ocr-model.json.
2) ocr/fixtures/parity.json – 3 маленьких кадра и ответ Python; тест tests/js/scale-ocr.test.mjs
   проверяет, что браузерный код даёт тот же результат.
"""
import base64
import json
import random
from pathlib import Path

import numpy as np
import torch

from common import locate, to_input
from synth import sample
from train import MODEL_JSON_PATH, Net, predict

HERE = Path(__file__).resolve().parent


def main() -> None:
    model = Net()
    model.load_state_dict(torch.load(HERE / "model.pt"))
    model.eval()
    rows = []
    for i in range(2000):
        img, text = sample(random.Random(9_000_000 + i))
        pred, conf = predict(model, to_input(img))
        rows.append((conf, pred == text))
    n = len(rows)
    best = 1.0
    grid = [round(float(t), 2) for t in np.arange(0.30, 1.0, 0.01)] + [0.995, 0.999, 0.9995, 0.9999, 0.99995, 0.99999]
    for thr in grid:
        wrong = sum(1 for c, ok in rows if c >= thr and not ok)
        if wrong / n <= 0.005:
            best = thr
            break
    answered = sum(1 for c, _ in rows if c >= best)
    correct = sum(1 for c, ok in rows if c >= best and ok)
    meta = json.loads(MODEL_JSON_PATH.read_text())
    # второй порог – «подсказка»: вес показывается, но подставляется только по нажатию весовщика
    sug = [ok for c, ok in rows if c >= 0.9]
    meta.update(conf_threshold=best, suggest_threshold=0.9, calibration={
        "suggest": {"threshold": 0.9, "answered": round(len(sug) / n, 3),
                    "confident_errors": round(sum(not ok for ok in sug) / n, 4)},
        "n": n, "threshold": best, "answered": round(answered / n, 3), "exact": round(correct / n, 3),
        "confident_errors": round((answered - correct) / n, 4), "all_exact_no_threshold": round(
            sum(ok for _, ok in rows) / n, 3)})
    MODEL_JSON_PATH.write_text(json.dumps(meta))
    print("порог", best, meta["calibration"])

    fx = []
    for i in range(3):
        img, text = sample(random.Random(70_000_000 + i))
        img.thumbnail((240, 240))
        img = img.convert("RGB")
        pred, conf = predict(model, to_input(img))
        rgba = np.asarray(img.convert("RGBA"), np.uint8)
        fx.append({"w": img.width, "h": img.height, "rgba": base64.b64encode(rgba.tobytes()).decode(),
                   "label": text, "text": pred, "conf": conf, "box": list(locate(img) or []),
                   "input_w": int(to_input(img).shape[2])})
    (HERE / "fixtures").mkdir(exist_ok=True)
    (HERE / "fixtures" / "parity.json").write_text(json.dumps(fx))
    print("fixtures:", [(f["label"], f["text"], round(f["conf"], 3)) for f in fx])


if __name__ == "__main__":
    main()
