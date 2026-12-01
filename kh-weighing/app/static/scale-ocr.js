// «Вес с фото табло» (ИИ-функция, задача #63, ADR-004).
// Нейросеть (~72 тыс. параметров, ocr-model.json) работает прямо в браузере – без интернета и бесплатно.
// Повторяет ocr/common.py и ocr/train.py: найти табло по красным пикселям → полоса 32×W → свёрточная сеть → CTC.
// Результат – только подсказка: вес подставляется в поле, сохраняет его весовщик.
(function (root) {
  "use strict";

  const H = 32, MIN_W = 48, MAX_W = 256, LOCATE_W = 320, MAX_PHOTO = 1280;

  // ---------- картинка: {w, h, data: Uint8ClampedArray RGBA} ----------

  // Уменьшение как Image.BOX в Pillow: среднее по входным пикселям, чьи центры попали в выходной пиксель.
  function boxWeights(inSize, outSize) {
    const scale = inSize / outSize, support = scale * 0.5, res = [];
    for (let x = 0; x < outSize; x++) {
      const center = (x + 0.5) * scale;
      const lo = Math.max(Math.trunc(center - support + 0.5), 0);
      const hi = Math.min(Math.trunc(center + support + 0.5), inSize);
      const idx = [];
      for (let i = lo; i < hi; i++) {
        const v = (i - center + 0.5) / scale;
        if (v > -0.5 && v <= 0.5) idx.push(i);   // box_filter в Pillow
      }
      if (!idx.length) idx.push(Math.min(inSize - 1, Math.max(0, Math.floor(center))));
      res.push(idx);
    }
    return res;
  }

  function resizeBox(img, ow, oh) {
    const wx = boxWeights(img.w, ow), wy = boxWeights(img.h, oh);
    const tmp = new Uint8ClampedArray(ow * img.h * 4);       // сначала по горизонтали (с округлением, как Pillow)
    for (let y = 0; y < img.h; y++) {
      for (let x = 0; x < ow; x++) {
        const ids = wx[x];
        for (let c = 0; c < 3; c++) {
          let s = 0;
          for (const i of ids) s += img.data[(y * img.w + i) * 4 + c];
          tmp[(y * ow + x) * 4 + c] = Math.round(s / ids.length);
        }
      }
    }
    const out = new Uint8ClampedArray(ow * oh * 4);
    for (let y = 0; y < oh; y++) {
      const ids = wy[y];
      for (let x = 0; x < ow; x++) {
        for (let c = 0; c < 3; c++) {
          let s = 0;
          for (const i of ids) s += tmp[(i * ow + x) * 4 + c];
          out[(y * ow + x) * 4 + c] = Math.round(s / ids.length);
        }
        out[(y * ow + x) * 4 + 3] = 255;
      }
    }
    return { w: ow, h: oh, data: out };
  }

  function crop(img, [x0, y0, x1, y1]) {
    const w = x1 - x0, h = y1 - y0, out = new Uint8ClampedArray(w * h * 4);
    for (let y = 0; y < h; y++) out.set(img.data.subarray(((y + y0) * img.w + x0) * 4, ((y + y0) * img.w + x1) * 4), y * w * 4);
    return { w, h, data: out };
  }

  // np.percentile с линейной интерполяцией (по умолчанию в numpy)
  function percentile(sorted, q) {
    const pos = (sorted.length - 1) * q / 100, lo = Math.floor(pos), hi = Math.ceil(pos);
    return sorted[lo] + (sorted[hi] - sorted[lo]) * (pos - lo);
  }

  function isLoose(r, g, b) {
    const gb = Math.max(g, b);
    return r > 70 && r - gb > 45 && r * 5 > gb * 7;
  }

  function isLit(r, g, b) {
    const gb = Math.max(g, b);
    return r > 100 && r - gb > 70 && r * 5 > gb * 8;
  }

  // Где на кадре цифры: рамка вокруг красных ярких пикселей (как locate() в ocr/common.py)
  function locate(img) {
    const k = LOCATE_W / img.w;
    const small = resizeBox(img, LOCATE_W, Math.max(1, Math.round(img.h * k)));
    const xs = [], ys = [];
    for (let y = 0; y < small.h; y++) {
      for (let x = 0; x < small.w; x++) {
        const i = (y * small.w + x) * 4;
        if (isLit(small.data[i], small.data[i + 1], small.data[i + 2])) { xs.push(x); ys.push(y); }
      }
    }
    if (xs.length < 30) return null;
    xs.sort((a, b) => a - b);
    ys.sort((a, b) => a - b);
    let x0 = percentile(xs, 1), x1 = percentile(xs, 99), y0 = percentile(ys, 2), y1 = percentile(ys, 98);
    const h = Math.max(y1 - y0, 4);
    // в той же полосе расширяем рамку влево/вправо по бледно-красным столбцам (блик, пересвет)
    const by0 = Math.trunc(y0), by1 = Math.min(small.h - 1, Math.trunc(y1)), band = [];
    for (let x = 0; x < small.w; x++) {
      let n = 0;
      for (let y = by0; y <= by1; y++) {
        const i = (y * small.w + x) * 4;
        if (isLoose(small.data[i], small.data[i + 1], small.data[i + 2])) n++;
      }
      band.push(n >= 2);
    }
    const gap = Math.trunc(h);
    for (let i = Math.trunc(x0); ;) {
      let nxt = -1;
      for (let j = i - 1; j > Math.max(-1, i - 1 - gap); j--) if (band[j]) { nxt = j; break; }
      if (nxt < 0) break;
      i = nxt; x0 = Math.min(x0, i);
    }
    for (let i = Math.trunc(x1); ;) {
      let nxt = -1;
      for (let j = i + 1; j < Math.min(band.length, i + 1 + gap); j++) if (band[j]) { nxt = j; break; }
      if (nxt < 0) break;
      i = nxt; x1 = Math.max(x1, i);
    }
    x0 -= 1.0 * h; x1 += 1.0 * h; y0 -= 0.3 * h; y1 += 0.3 * h;
    x0 = Math.max(0, x0); y0 = Math.max(0, y0); x1 = Math.min(small.w, x1); y1 = Math.min(small.h, y1);
    return [Math.round(x0 / k), Math.round(y0 / k), Math.round(x1 / k), Math.round(y1 / k)];
  }

  // Кадр → {x: Float32Array 3×32×W, w, box}
  function toInput(img) {
    if (img.w > MAX_PHOTO) img = resizeBox(img, MAX_PHOTO, Math.round(img.h * MAX_PHOTO / img.w));
    const box = locate(img);
    if (box) img = crop(img, box);
    const w = Math.min(MAX_W, Math.max(MIN_W, Math.round(H * img.w / Math.max(img.h, 1) / 4) * 4));
    const r = resizeBox(img, w, H), x = new Float32Array(3 * H * w);
    for (let c = 0; c < 3; c++) for (let i = 0; i < H * w; i++) x[c * H * w + i] = r.data[i * 4 + c] / 255;
    return { x, w, box, found: !!box };
  }

  // ---------- нейросеть ----------

  function b64f32(s) {
    const bin = atob(s), u8 = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) u8[i] = bin.charCodeAt(i);
    return new Float32Array(u8.buffer);
  }

  function loadModel(json) {
    return { ...json, layers: json.layers.map((l) => ({ ...l, w: b64f32(l.w), b: b64f32(l.b) })) };
  }

  function conv(x, C, Hh, W, L, relu) {
    const { out: O, kh, kw, ph, pw, w, b } = L;
    const OH = Hh + 2 * ph - kh + 1, OW = W + 2 * pw - kw + 1, y = new Float32Array(O * OH * OW);
    for (let o = 0; o < O; o++) {
      for (let i = 0; i < OH; i++) {
        for (let j = 0; j < OW; j++) {
          let s = b[o];
          for (let c = 0; c < C; c++) {
            for (let u = 0; u < kh; u++) {
              const yy = i + u - ph;
              if (yy < 0 || yy >= Hh) continue;
              const xRow = (c * Hh + yy) * W, wRow = ((o * C + c) * kh + u) * kw;
              for (let v = 0; v < kw; v++) {
                const xx = j + v - pw;
                if (xx >= 0 && xx < W) s += x[xRow + xx] * w[wRow + v];
              }
            }
          }
          y[(o * OH + i) * OW + j] = relu && s < 0 ? 0 : s;
        }
      }
    }
    return { x: y, C: O, H: OH, W: OW };
  }

  function maxpool(t, [ph, pw]) {
    const OH = Math.floor(t.H / ph), OW = Math.floor(t.W / pw), y = new Float32Array(t.C * OH * OW);
    for (let c = 0; c < t.C; c++) {
      for (let i = 0; i < OH; i++) {
        for (let j = 0; j < OW; j++) {
          let m = -Infinity;
          for (let u = 0; u < ph; u++) for (let v = 0; v < pw; v++) m = Math.max(m, t.x[(c * t.H + i * ph + u) * t.W + j * pw + v]);
          y[(c * OH + i) * OW + j] = m;
        }
      }
    }
    return { x: y, C: t.C, H: OH, W: OW };
  }

  function forward(model, x, w) {
    let t = { x, C: 3, H, W: w };
    model.layers.forEach((L, i) => {
      t = conv(t.x, t.C, t.H, t.W, L, i < model.layers.length - 1);
      if (L.pool) t = maxpool(t, L.pool);
    });
    return t;   // C=11 классов × H=1 × W/2 столбцов
  }

  // Жадное CTC-декодирование (как decode() в train.py): уверенность цифры – пик вероятности на её отрезке,
  // уверенность ответа – наименьшая из цифр
  function decode(model, t) {
    const K = t.C, T = t.W, peaks = [];
    let out = "", prev = 0;
    for (let s = 0; s < T; s++) {
      let mx = -Infinity, best = 0;
      for (let k = 0; k < K; k++) if (t.x[k * T + s] > mx) { mx = t.x[k * T + s]; best = k; }
      let sum = 0;
      for (let k = 0; k < K; k++) sum += Math.exp(t.x[k * T + s] - mx);
      if (best !== 0 && best !== prev) { out += model.classes[best]; peaks.push(1 / sum); }
      else if (best !== 0) peaks[peaks.length - 1] = Math.max(peaks[peaks.length - 1], 1 / sum);
      prev = best;
    }
    return { text: out, conf: out ? Math.min(...peaks) : 0 };
  }

  // Главная функция: кадр → {weight, conf, text, found}
  function recognize(model, img) {
    const inp = toInput(img);
    const { text, conf } = decode(model, forward(model, inp.x, inp.w));
    const digits = text.replace(/^0+(?=\d)/, "");
    return { text: digits, weight: digits ? Number(digits) : null, conf, found: inp.found, box: inp.box };
  }

  const api = { recognize, loadModel, toInput, forward, decode, locate, resizeBox };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else root.ScaleOCR = api;
})(typeof window !== "undefined" ? window : globalThis);
