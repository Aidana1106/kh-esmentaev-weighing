"""Синтетические фото весового табло (красные 7-сегментные цифры) для обучения и проверки (#63).

Реальных фото мало, поэтому модель учим на сгенерированных: тёмная панель, 5–7 знакомест, вес
прижат вправо, у незажжённых сегментов – слабая «тень» (как на настоящем табло), иногда горит точка,
надпись «kg», стена вокруг. Потом портим кадр как камера телефона: наклон, перспектива, размытие,
блик, засветка, шум, JPEG. Эталон – вес без точки (точка на табло хозяйства – разделитель, 92.15 = 9 215 кг).

    python ocr/synth.py --n 12 --out /tmp/synth   # посмотреть примеры
"""
import argparse
import io
import random
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

SEGMENTS = {
    "0": "abcdef", "1": "bc", "2": "abged", "3": "abgcd", "4": "fgbc",
    "5": "afgcd", "6": "afgedc", "7": "abc", "8": "abcdefg", "9": "abcdfg",
}


def _seg_polys(x, y, w, h, t, slant):
    """Многоугольники 7 сегментов знакоместа. t – толщина сегмента, slant – наклон (доля ширины)."""
    def sk(px, py):  # наклон вправо: чем выше, тем правее
        return (px + slant * (y + h - py), py)

    g = t * 0.25  # зазор между сегментами
    hm = y + h / 2

    def hseg(yc):
        return [sk(x + t / 2 + g, yc), sk(x + t + g, yc - t / 2), sk(x + w - t - g, yc - t / 2),
                sk(x + w - t / 2 - g, yc), sk(x + w - t - g, yc + t / 2), sk(x + t + g, yc + t / 2)]

    def vseg(xc, y0, y1):
        return [sk(xc, y0 + g), sk(xc + t / 2, y0 + t / 2 + g), sk(xc + t / 2, y1 - t / 2 - g),
                sk(xc, y1 - g), sk(xc - t / 2, y1 - t / 2 - g), sk(xc - t / 2, y0 + t / 2 + g)]

    return {
        "a": hseg(y + t / 2), "g": hseg(hm), "d": hseg(y + h - t / 2),
        "f": vseg(x + t / 2, y + t / 2, hm), "b": vseg(x + w - t / 2, y + t / 2, hm),
        "e": vseg(x + t / 2, hm, y + h - t / 2), "c": vseg(x + w - t / 2, hm, y + h - t / 2),
    }


def random_weight(rnd: random.Random) -> str:
    """Вес для кадра. Каждая цифра на каждой позиции равновероятна – иначе модель плохо учит первую цифру
    (первая версия путала первую 6↔8 и 9↔5, потому что первыми чаще всего были 1–3)."""
    n = rnd.choices([1, 2, 3, 4, 5], [0.02, 0.04, 0.14, 0.4, 0.4])[0]
    s = str(rnd.randint(1, 9) if n > 1 else rnd.randint(0, 9)) + "".join(str(rnd.randint(0, 9)) for _ in range(n - 1))
    if n > 1 and rnd.random() < 0.4:
        s = s[:-1] + "0"                       # дискретность весов 10/20 кг
    return s


def render(text: str, rnd: random.Random) -> Image.Image:
    """Один кадр с табло, на котором горит text (только цифры)."""
    cells = max(len(text), rnd.choice([5, 6, 6, 7]))
    ch = rnd.randint(70, 110)                    # высота цифры, px
    cw = ch * rnd.uniform(0.5, 0.62)
    gap = cw * rnd.uniform(0.25, 0.45)
    t = ch * rnd.uniform(0.12, 0.17)
    slant = rnd.uniform(0.0, 0.12)
    pad_x, pad_y = rnd.uniform(0.3, 0.8) * ch, rnd.uniform(0.25, 0.5) * ch
    kg = rnd.random() < 0.7
    pw = int(2 * pad_x + cells * cw + (cells - 1) * gap + (ch * 0.7 if kg else 0))
    ph = int(2 * pad_y + ch)

    # сцена: стена вокруг табло
    sw, sh = int(pw * rnd.uniform(1.1, 1.6)), int(ph * rnd.uniform(1.4, 2.6))
    wall = tuple(rnd.randint(60, 210) for _ in range(3)) if rnd.random() < 0.5 else (
        rnd.randint(140, 200), rnd.randint(110, 170), rnd.randint(80, 130))
    scene = Image.new("RGB", (sw, sh), wall)
    noise = np.random.default_rng(rnd.randint(0, 2**31)).normal(0, rnd.uniform(3, 14), (sh, sw, 1))
    scene = Image.fromarray(np.clip(np.asarray(scene, np.float32) + noise, 0, 255).astype(np.uint8))
    ox, oy = rnd.randint(0, sw - pw), rnd.randint(0, sh - ph)
    d = ImageDraw.Draw(scene)
    panel = rnd.randint(12, 60)
    d.rectangle([ox - 6, oy - 6, ox + pw + 6, oy + ph + 6], fill=(panel + 20,) * 3)
    d.rectangle([ox, oy, ox + pw, oy + ph], fill=(panel + rnd.randint(0, 12), panel, panel + rnd.randint(0, 8)))

    lit = Image.new("L", scene.size, 0)        # маска горящих сегментов
    ghost = Image.new("L", scene.size, 0)      # маска «теней»
    dl, dg = ImageDraw.Draw(lit), ImageDraw.Draw(ghost)
    shown = text.rjust(cells)
    dot_at = rnd.randrange(cells - 1) if rnd.random() < 0.4 else None
    for i, c in enumerate(shown):
        x = ox + pad_x + i * (cw + gap)
        polys = _seg_polys(x, oy + pad_y, cw, ch, t, slant)
        on = SEGMENTS.get(c, "")
        for s, p in polys.items():
            (dl if s in on else dg).polygon(p, fill=255)
        r = t * 0.55
        dx, dy = x + cw + gap / 2, oy + pad_y + ch - r
        (dl if i == dot_at else dg).ellipse([dx - r, dy - r, dx + r, dy + r], fill=255)

    # цвет светодиодов: от чисто красного до розового (на фото табло хозяйства – около 247/104/117)
    gb = rnd.uniform(0, 100)
    red = np.array([rnd.randint(200, 255), gb + rnd.uniform(-10, 10), gb + rnd.uniform(-5, 20)], np.float32)
    ghost_a = rnd.uniform(0.02, 0.4)   # «тени» незажжённых сегментов: на реальном табло хорошо видны
    base = np.asarray(scene, np.float32)
    g = np.asarray(ghost, np.float32)[..., None] / 255
    base = base * (1 - g * ghost_a * 2) + g * ghost_a * red
    lm = np.asarray(lit.filter(ImageFilter.GaussianBlur(rnd.uniform(0.3, 1.5))), np.float32)[..., None] / 255
    glow = np.asarray(lit.filter(ImageFilter.GaussianBlur(ch * rnd.uniform(0.05, 0.15))), np.float32)[..., None] / 255
    core = np.minimum(lm * rnd.uniform(0.0, 0.5) ** 2, 1) * 255          # засветка: середина сегмента белеет
    base = base * (1 - lm) + lm * red + glow * red * rnd.uniform(0.1, 0.5)
    base = base + core * np.array([0.3, 1.0, 0.9])
    img = Image.fromarray(np.clip(base, 0, 255).astype(np.uint8))

    if kg:
        try:
            font = ImageFont.truetype("DejaVuSans-Bold.ttf", int(ch * 0.4))
        except OSError:
            font = ImageFont.load_default()
        ImageDraw.Draw(img).text((ox + pw - ch * 0.6, oy + pad_y + ch * 0.45), "kg",
                                 fill=(rnd.randint(150, 230),) * 3, font=font)
    return _camera(img, rnd)


def _camera(img: Image.Image, rnd: random.Random) -> Image.Image:
    """Искажения камеры телефона."""
    w, h = img.size
    m = 0.12 * rnd.random()
    # углы исходного четырёхугольника в порядке PIL: левый верх, левый низ, правый низ, правый верх
    src = [(rnd.uniform(0, m) * w, rnd.uniform(0, m) * h), (rnd.uniform(0, m) * w, h - rnd.uniform(0, m) * h),
           (w - rnd.uniform(0, m) * w, h - rnd.uniform(0, m) * h), (w - rnd.uniform(0, m) * w, rnd.uniform(0, m) * h)]
    img = img.transform((w, h), Image.QUAD, sum(src, ()), Image.BILINEAR)
    img = img.rotate(rnd.uniform(-7, 7), Image.BILINEAR, expand=False, fillcolor=img.getpixel((0, 0)))
    if rnd.random() < 0.3:                      # блик
        a = np.asarray(img, np.float32)
        cx, cy, r = rnd.uniform(0, w), rnd.uniform(0, h), rnd.uniform(0.1, 0.4) * w
        yy, xx = np.mgrid[0:h, 0:w]
        spot = np.exp(-((xx - cx) ** 2 + (yy - cy) ** 2) / (2 * r * r))[..., None] * rnd.uniform(40, 130)
        img = Image.fromarray(np.clip(a + spot, 0, 255).astype(np.uint8))
    a = np.asarray(img, np.float32) * rnd.uniform(0.55, 1.25) + rnd.uniform(-25, 25)   # экспозиция
    a += np.random.default_rng(rnd.randint(0, 2**31)).normal(0, rnd.uniform(0, 10), a.shape)
    img = Image.fromarray(np.clip(a, 0, 255).astype(np.uint8))
    if rnd.random() < 0.5:
        img = img.filter(ImageFilter.GaussianBlur(rnd.uniform(0.3, 2.2)))
    if rnd.random() < 0.2:                      # смаз от движения
        k = rnd.choice([3, 5])
        img = img.filter(ImageFilter.BoxBlur(1)).filter(ImageFilter.Kernel((k, k), [1 / k if i // k == k // 2 else 0
                                                                                    for i in range(k * k)]))
    s = rnd.uniform(0.35, 1.0)                 # разрешение
    img = img.resize((max(32, int(w * s)), max(16, int(h * s))), Image.BILINEAR)
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=rnd.randint(35, 92))
    return Image.open(io.BytesIO(buf.getvalue())).convert("RGB")


def sample(rnd: random.Random) -> tuple[Image.Image, str]:
    text = random_weight(rnd)
    return render(text, rnd), text


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=12)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--out", default="synth_preview")
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    rnd = random.Random(a.seed)
    for i in range(a.n):
        im, txt = sample(rnd)
        im.save(out / f"{txt}_{i}.jpg")
    print(f"{a.n} картинок в {out}")
