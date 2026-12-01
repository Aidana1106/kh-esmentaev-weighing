"""Базовое решение без ИИ (#63): классический декодер 7-сегментных цифр и Tesseract.

decode7: находим горящие пиксели (красное и яркое), режем по пустым столбцам на цифры,
в каждой цифре смотрим 7 зон – горит/не горит – и по таблице получаем цифру.
Нет обучения: только пороги и геометрия. Если хоть одна цифра не узнана – «не уверен» (None).
"""
import subprocess
import tempfile

import numpy as np
from PIL import Image

from common import lit_mask, locate

PATTERNS = {  # a b c d e f g
    (1, 1, 1, 1, 1, 1, 0): "0", (0, 1, 1, 0, 0, 0, 0): "1", (1, 1, 0, 1, 1, 0, 1): "2",
    (1, 1, 1, 1, 0, 0, 1): "3", (0, 1, 1, 0, 0, 1, 1): "4", (1, 0, 1, 1, 0, 1, 1): "5",
    (1, 0, 1, 1, 1, 1, 1): "6", (1, 1, 1, 0, 0, 0, 0): "7", (1, 1, 1, 1, 1, 1, 1): "8",
    (1, 1, 1, 1, 0, 1, 1): "9", (1, 1, 1, 0, 0, 1, 0): "7", (0, 0, 1, 1, 1, 1, 1): "6",
    (1, 1, 1, 0, 0, 1, 1): "9",
}


def _crop(img: Image.Image) -> np.ndarray:
    img = img.convert("RGB")
    box = locate(img)
    if box:
        img = img.crop(box)
    k = 80 / img.height
    return np.asarray(img.resize((max(8, round(img.width * k)), 80), Image.BOX))


def _digit(m: np.ndarray) -> str | None:
    h, w = m.shape
    if w < 0.35 * h:
        return "1"

    def on(y0, y1, x0, x1):
        z = m[int(y0 * h):max(int(y1 * h), int(y0 * h) + 1), int(x0 * w):max(int(x1 * w), int(x0 * w) + 1)]
        return int(z.mean() > 0.25)

    seg = (on(0, .16, .3, .7), on(.15, .45, .65, 1), on(.55, .85, .6, 1), on(.84, 1, .3, .7),
           on(.55, .85, 0, .4), on(.15, .45, 0, .35), on(.42, .58, .3, .7))
    return PATTERNS.get(seg)


def decode7(img: Image.Image) -> tuple[str | None, str]:
    """→ (вес или None, пояснение)."""
    m = lit_mask(_crop(img))
    rows = np.nonzero(m.sum(1) > 0)[0]
    if len(rows) < 10:
        return None, "не найдены горящие сегменты"
    m = m[rows[0]:rows[-1] + 1]
    full_h = m.shape[0]
    cols = m.sum(0) > 0
    out, x = [], 0
    while x < len(cols):
        if not cols[x]:
            x += 1
            continue
        x0 = x
        while x < len(cols) and cols[x]:
            x += 1
        blob = m[:, x0:x]
        r = np.nonzero(blob.sum(1) > 0)[0]
        if r[-1] - r[0] < 0.5 * full_h:      # точка или мусор
            continue
        d = _digit(blob[r[0]:r[-1] + 1])
        if d is None:
            return None, f"цифра №{len(out) + 1} не узнана"
        out.append(d)
    text = "".join(out).lstrip("0") or ("0" if out else "")
    return (text or None), "ok"


def tesseract(img: Image.Image) -> tuple[str | None, str]:
    """Tesseract 5 (открытый OCR): горящие сегменты чёрным на белом, одна строка, только цифры."""
    m = lit_mask(_crop(img))
    pic = Image.fromarray(np.where(m, 0, 255).astype(np.uint8)).resize((m.shape[1] * 2, 160))
    with tempfile.NamedTemporaryFile(suffix=".png") as f:
        pic.save(f.name)
        r = subprocess.run(["tesseract", f.name, "-", "--psm", "7", "-c", "tessedit_char_whitelist=0123456789"],
                           capture_output=True, text=True, timeout=30, check=False)
    text = "".join(c for c in r.stdout if c.isdigit()).lstrip("0")
    return (text or None), r.stdout.strip()
