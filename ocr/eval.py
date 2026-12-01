"""Замер ИИ-функции «Вес с фото табло» (#63) по образцу ЛЗ 12.

Наборы:
  real  – настоящие фото табло, ocr/photos/<вес>_<n>.jpg; эталон – имя файла (снимала команда, не модель)
  synth – 300 сгенерированных кадров, которых модель не видела при обучении (другие seed)
  hf    – чужой синтетический набор MiXaiLL76/7SEG_OCR (Hugging Face, MIT): другой генератор, другие цвета.
          Берём записи только из цифр и точек; эталон – цифры подряд (точку не читаем, как на нашем табло)
Подходы:
  decode7  – без ИИ: классический декодер 7 сегментов (ocr/baseline.py)
  tesseract – открытый OCR Tesseract 5
  cnn      – наша нейросеть (ocr/train.py); при уверенности ниже порога отвечает «не уверен»
  vlm      – открытая модель зрения через Ollama (по умолчанию qwen2.5vl:3b), только с --vlm

    python ocr/eval.py               # без Ollama
    python ocr/eval.py --vlm         # нужен Ollama на localhost:11434
→ ocr/results.json, ocr/raw/<подход>_<набор>.jsonl
"""
import argparse
import base64
import io
import json
import os
import random
import statistics
import time
from pathlib import Path

import numpy as np
import requests
import torch
from PIL import Image

from baseline import decode7, tesseract
from common import load, locate, normalize_label, to_input
from synth import sample
from train import Net, predict

HERE = Path(__file__).resolve().parent
MODEL_JSON = HERE.parent / "kh-weighing" / "app" / "static" / "ocr-model.json"
VLM = os.environ.get("OLLAMA_VLM", "qwen2.5vl:3b")
OLLAMA = os.environ.get("OLLAMA_URL", "http://localhost:11434")
VLM_PROMPT = ("This is a photo of a truck scale display with red seven-segment digits. "
              "What weight number is shown? Ignore the decimal point and the 'kg' label, ignore unlit segments. "
              'Answer only JSON: {"digits": "<digits only>"}')


HF_URL = "https://huggingface.co/api/datasets/MiXaiLL76/7SEG_OCR/parquet/default/train"


def hf_dataset(n: int) -> list[tuple[str, Image.Image, str]]:
    import pandas as pd  # только для этого набора

    files = requests.get(HF_URL, timeout=60).json()
    df = pd.concat([pd.read_parquet(io.BytesIO(requests.get(u, timeout=300).content)) for u in files])
    out = []
    for i, row in df.reset_index(drop=True).iterrows():
        text = str(row["text"])
        if not text or any(c not in "0123456789." for c in text) or not any(c.isdigit() for c in text):
            continue
        img = Image.open(io.BytesIO(row["image"]["bytes"]))
        out.append((f"hf_{i:04d}", load(img), normalize_label(text.replace(".", ""))))
        if len(out) >= n:
            break
    return out


def datasets(n_synth: int, n_hf: int = 0) -> dict[str, list[tuple[str, Image.Image, str]]]:
    real = [(p.name, load(Image.open(p)), normalize_label(p.stem))
            for p in sorted((HERE / "photos").iterdir()) if p.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp")]
    synth = []
    for i in range(n_synth):
        img, text = sample(random.Random(50_000_000 + i))
        synth.append((f"synth_{i:03d}", img, text))
    data = {"real": real, "synth": synth}
    if n_hf:
        data["hf"] = hf_dataset(n_hf)
    return data


def make_cnn():
    model = Net()
    model.load_state_dict(torch.load(HERE / "model.pt"))
    model.eval()
    thr = json.loads(MODEL_JSON.read_text()).get("conf_threshold", 0.9)

    def run(img):
        text, conf = predict(model, to_input(img))
        text = text.lstrip("0") or ("0" if text else "")
        found = locate(img) is not None
        mean = [round(float(v)) for v in np.asarray(img.convert("RGB")).reshape(-1, 3).mean(0)]
        return (text if text and conf >= thr else None), {"text": text, "conf": round(conf, 4), "found": found,
                                                          "mean_rgb": mean}
    return run


def vlm(img: Image.Image):
    buf = io.BytesIO()
    im = img.copy()
    im.thumbnail((640, 640))
    im.save(buf, "JPEG", quality=90)
    try:
        r = _vlm_call(buf)
    except requests.RequestException as e:          # сбой сервера модели – считаем «не ответила»
        return None, {"error": str(e)[:200]}
    raw = r.json()["message"]["content"]
    try:
        d = "".join(c for c in str(json.loads(raw).get("digits", "")) if c.isdigit()).lstrip("0")
    except (json.JSONDecodeError, AttributeError):
        d = ""
    return (d or None), {"raw": raw}


def _vlm_call(buf):
    r = requests.post(f"{OLLAMA}/api/chat", timeout=180, json={
        "model": VLM, "stream": False, "format": "json", "options": {"temperature": 0, "seed": 12},
        "messages": [{"role": "user", "content": VLM_PROMPT, "images": [base64.b64encode(buf.getvalue()).decode()]}]})
    r.raise_for_status()
    return r


def metrics(rows):
    n = len(rows)
    answered = [r for r in rows if r["pred"] is not None]
    right = sum(r["pred"] == r["label"] for r in rows)
    wrong_conf = sum(r["pred"] is not None and r["pred"] != r["label"] for r in rows)
    return {"n": n, "exact": round(right / n, 3), "answered": round(len(answered) / n, 3),
            "exact_when_answered": round(right / len(answered), 3) if answered else None,
            "confident_errors": round(wrong_conf / n, 3), "wrong_n": wrong_conf, "abstain_n": n - len(answered),
            "ms_per_image": round(statistics.mean(r["ms"] for r in rows), 1)}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--vlm", action="store_true")
    ap.add_argument("--synth", type=int, default=300)
    ap.add_argument("--vlm-synth", type=int, default=15, help="сколько синтетических кадров давать VLM (медленно, ~30 с на кадр)")
    ap.add_argument("--hf", type=int, default=0, help="сколько кадров взять из MiXaiLL76/7SEG_OCR")
    a = ap.parse_args()
    data = datasets(a.synth, a.hf)
    approaches = {"decode7": decode7, "tesseract": tesseract, "cnn": make_cnn()}
    if a.vlm:
        approaches["vlm"] = vlm
    (HERE / "raw").mkdir(exist_ok=True)
    res = {"date": time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime()), "vlm_model": VLM if a.vlm else None,
           "sizes": {k: len(v) for k, v in data.items()}, "results": {}}
    for name, fn in approaches.items():
        for ds, items in data.items():
            if name == "vlm" and ds in ("synth", "hf"):
                items = items[: a.vlm_synth]
            if not items:
                continue
            rows = []
            for fid, img, label in items:
                t = time.perf_counter()
                pred, info = fn(img)
                rows.append({"id": fid, "label": label, "pred": pred, "ms": round((time.perf_counter() - t) * 1000, 1),
                             "info": info})
            (HERE / "raw" / f"{name}_{ds}.jsonl").write_text(
                "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")
            m = metrics(rows)
            res["results"].setdefault(name, {})[ds] = m
            print(f"{name:9s} {ds:5s} n={m['n']:3d} точно={m['exact']:.3f} ответил={m['answered']:.3f} "
                  f"уверенных ошибок={m['confident_errors']:.3f} {m['ms_per_image']} мс", flush=True)
    (HERE / "results.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
