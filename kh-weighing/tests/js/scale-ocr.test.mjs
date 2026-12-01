// «Вес с фото табло» (#63): браузерная нейросеть даёт тот же ответ, что Python (ocr/calibrate.py → fixtures).
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";

const require = createRequire(import.meta.url);
const ocr = require("../../app/static/scale-ocr.js");
const model = ocr.loadModel(JSON.parse(readFileSync(new URL("../../app/static/ocr-model.json", import.meta.url))));
const fixtures = JSON.parse(readFileSync(new URL("../../../ocr/fixtures/parity.json", import.meta.url)));

test("в модели есть порог уверенности", () => {
  assert.ok(model.conf_threshold > 0 && model.conf_threshold < 1);
});

for (const [i, f] of fixtures.entries()) {
  test(`кадр ${i + 1} (на табло ${f.label}): как в Python`, () => {
    const img = { w: f.w, h: f.h, data: new Uint8ClampedArray(Buffer.from(f.rgba, "base64")) };
    const box = ocr.locate(img);
    assert.deepEqual(box ?? [], f.box);
    const inp = ocr.toInput(img);
    assert.equal(inp.w, f.input_w);
    const r = ocr.recognize(model, img);
    assert.equal(r.text, f.text.replace(/^0+(?=\d)/, ""));
    assert.ok(Math.abs(r.conf - f.conf) < 1e-3, `уверенность ${r.conf} против ${f.conf}`);
  });
}

test("пустой кадр – табло не найдено, вес не подставляется", () => {
  const img = { w: 200, h: 100, data: new Uint8ClampedArray(200 * 100 * 4).fill(40) };
  const r = ocr.recognize(model, img);
  assert.equal(r.found, false);
});
