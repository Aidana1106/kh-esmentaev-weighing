"""Общее для распознавания табло (#63): поиск табло на кадре и подготовка входа модели.

Та же логика повторена в kh-weighing/app/static/scale-ocr.js – при изменении менять оба места
(тест tests/js/scale-ocr.test.mjs сверяет результат с Python на одних и тех же картинках).
"""
import numpy as np
from PIL import Image, ImageOps

H = 32                 # высота входа модели
MIN_W, MAX_W = 48, 256  # ширина входа (пропорционально кадру табло)
LOCATE_W = 320          # ширина уменьшенного кадра для поиска табло
MAX_PHOTO = 1280        # большие фото сначала уменьшаем (в браузере так же)


def jsround(v: float) -> int:
    """Округление как Math.round в браузере (Python round() округляет 0,5 к чётному)."""
    return int(np.floor(v + 0.5))


def load(img: Image.Image) -> Image.Image:
    """Как в браузере: поворот по EXIF, RGB, не шире 1280 px."""
    img = ImageOps.exif_transpose(img).convert("RGB")
    if img.width > MAX_PHOTO:
        img = img.resize((MAX_PHOTO, jsround(img.height * MAX_PHOTO / img.width)), Image.BOX)
    return img


def lit_mask(rgb: np.ndarray) -> np.ndarray:
    """Горящие сегменты: красное и яркое. rgb – uint8 H×W×3."""
    r = rgb[..., 0].astype(np.int16)
    gb = np.maximum(rgb[..., 1], rgb[..., 2]).astype(np.int16)
    return (r > 100) & (r - gb > 70) & (r * 5 > gb * 8)   # r > 1,6·gb: отсекает коричневые и бежевые стены


def loose_mask(rgb: np.ndarray) -> np.ndarray:
    """Слабее lit_mask: бледные и засвеченные цифры (блик, пересвет)."""
    r = rgb[..., 0].astype(np.int16)
    gb = np.maximum(rgb[..., 1], rgb[..., 2]).astype(np.int16)
    return (r > 70) & (r - gb > 45) & (r * 5 > gb * 7)   # r > 1,4·gb: бледно-розовое, но не коричневая стена


def locate(img: Image.Image) -> tuple[int, int, int, int] | None:
    """Прямоугольник с цифрами (x0, y0, x1, y1) в координатах исходного кадра или None.
    1) ярко-красные пиксели → ядро; 2) в той же полосе по высоте расширяем влево/вправо, пока рядом
    есть хотя бы бледно-красные столбцы (иначе при блике крайние цифры отрезались бы)."""
    img = img.convert("RGB")
    k = LOCATE_W / img.width
    small = np.asarray(img.resize((LOCATE_W, max(1, jsround(img.height * k))), Image.BOX))
    ys, xs = np.nonzero(lit_mask(small))
    if len(xs) < 30:
        return None
    x0, x1 = np.percentile(xs, [1, 99])
    y0, y1 = np.percentile(ys, [2, 98])
    h = max(y1 - y0, 4)
    band = loose_mask(small[int(y0):min(small.shape[0] - 1, int(y1)) + 1]).sum(0) >= 2   # столбцы с красным
    gap = int(h)
    i = int(x0)
    while True:                                  # влево
        nxt = [j for j in range(i - 1, max(-1, i - 1 - gap), -1) if band[j]]
        if not nxt:
            break
        i = nxt[0]
        x0 = min(x0, i)
    i = int(x1)
    while True:                                  # вправо
        nxt = [j for j in range(i + 1, min(len(band), i + 1 + gap)) if band[j]]
        if not nxt:
            break
        i = nxt[0]
        x1 = max(x1, i)
    x0, x1 = x0 - 1.0 * h, x1 + 1.0 * h    # с запасом: иначе крайняя цифра обрезается
    y0, y1 = y0 - 0.3 * h, y1 + 0.3 * h
    x0, y0 = max(0, x0), max(0, y0)
    x1, y1 = min(small.shape[1], x1), min(small.shape[0], y1)
    return jsround(x0 / k), jsround(y0 / k), jsround(x1 / k), jsround(y1 / k)


def to_input(img: Image.Image, box=None) -> np.ndarray:
    """Кадр → float32 3×32×W (0..1). box=None – искать табло; если не нашли – весь кадр."""
    img = load(img)
    if box is None:
        box = locate(img)
    if box is not None:
        img = img.crop(box)
    w = int(np.clip(jsround(H * img.width / max(img.height, 1) / 4) * 4, MIN_W, MAX_W))   # кратно 4 для модели
    x = np.asarray(img.resize((w, H), Image.BOX), dtype=np.float32) / 255.0
    return x.transpose(2, 0, 1).copy()


def normalize_label(s: str) -> str:
    """Эталон из имени файла: «9215_1.jpg» → «9215»."""
    return s.split("_")[0].split(".")[0].lstrip("0") or "0"
