"use strict";

// localStorage только для удобств (язык, кэш справочников); может быть недоступен
const store = {
  get(k) { try { return JSON.parse(localStorage.getItem(k)); } catch { return null; } },
  set(k, v) { try { localStorage.setItem(k, JSON.stringify(v)); } catch { /* приватный режим */ } },
  del(k) { try { localStorage.removeItem(k); } catch { /* ignore */ } },
};

// ---------- Состояние ----------
const state = {
  lang: store.get("kh.lang") || "ru",
  me: store.get("kh.me"),
  vehicles: [],
  fields: [],
  serverTrips: [],      // рейсы за сегодня с сервера
  outbox: [],           // рейсы, ещё не принятые сервером
  online: navigator.onLine,
  tareManual: false,
  editing: null,
  tab: "entry",
  ocr: null,          // последнее распознавание с фото табло, подставленное в форму (#63)
  ocrModel: null,     // Promise модели, грузится при первом фото
  config: { weight_check: true, weight_check_threshold_pct: 15 },
};

// ---------- Утилиты ----------
const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const fmtKg = (n) => Number(n).toLocaleString("ru-RU");
const fmtT = (kg) => (Number(kg) / 1000).toLocaleString("ru-RU", { minimumFractionDigits: 1, maximumFractionDigits: 1 });
const pad = (n) => String(n).padStart(2, "0");
const hhmm = (d) => `${pad(d.getHours())}:${pad(d.getMinutes())}`;
const localDate = (d) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
const uuid = () => (crypto.randomUUID ? crypto.randomUUID() :
  "10000000-1000-4000-8000-100000000000".replace(/[018]/g, (c) => (c ^ (crypto.getRandomValues(new Uint8Array(1))[0] & (15 >> (c / 4)))).toString(16)));

function t(key, ...args) {
  const v = (I18N[state.lang] || I18N.ru)[key] ?? I18N.ru[key] ?? key;
  return typeof v === "function" ? v(...args) : v;
}

let toastTimer;
function toast(msg) {
  const el = $("toast");
  el.textContent = msg;
  el.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { el.hidden = true; }, 3500);
}

// ---------- API ----------
class NetworkError extends Error {}

async function api(method, path, body) {
  let res;
  try {
    res = await fetch(path, {
      method,
      credentials: "same-origin",
      headers: body ? { "Content-Type": "application/json" } : {},
      body: body ? JSON.stringify(body) : undefined,
    });
  } catch {
    setOnline(false);
    throw new NetworkError("network");
  }
  setOnline(true);
  let data = null;
  try { data = await res.json(); } catch { /* пустой ответ */ }
  if (res.status === 401 && path !== "/api/auth/login") onUnauthorized();
  return { ok: res.ok, status: res.status, data };
}

function setOnline(v) {
  state.online = v;
  renderPill();
}

// ---------- Язык (НФТ-08) ----------
function applyI18n() {
  document.documentElement.lang = state.lang === "kk" ? "kk" : "ru";
  document.querySelectorAll("[data-i18n]").forEach((el) => { el.textContent = t(el.dataset.i18n); });
  document.querySelectorAll(".lang-toggle").forEach((b) => {
    b.textContent = state.lang === "ru" ? "ҚАЗ" : "РУС";
    b.setAttribute("aria-label", state.lang === "ru" ? "Қазақ тілі" : "Русский язык");
  });
  document.title = `${t("tab_entry")} · ${t("brand")}`;
  renderAll();
}

function toggleLang() {
  state.lang = state.lang === "ru" ? "kk" : "ru";
  store.set("kh.lang", state.lang);
  applyI18n();
}

// ---------- Вход ----------
function showLogin(message) {
  $("appView").hidden = true;
  $("loginView").hidden = false;
  $("loginError").textContent = message || "";
  $("loginInput").focus();
}

function showApp() {
  $("loginView").hidden = true;
  $("appView").hidden = false;
  $("userName").textContent = state.me ? state.me.name : "";
  document.querySelectorAll("[data-admin]").forEach((el) => { el.hidden = !(state.me && state.me.role === "admin"); });
}

function onUnauthorized() {
  state.me = null;
  store.del("kh.me");
  showLogin(t("unauthorized"));
}

async function doLogin(e) {
  e.preventDefault();
  const login = $("loginInput").value.trim();
  const password = $("passwordInput").value;
  if (!login || !password) { $("loginError").textContent = t("required"); return; }
  try {
    const r = await api("POST", "/api/auth/login", { login, password });
    if (!r.ok) { $("loginError").textContent = t(r.data?.code || "server"); return; }
    state.me = r.data;
    store.set("kh.me", r.data);
    $("passwordInput").value = "";
    await startApp();
  } catch {
    $("loginError").textContent = t("network");
  }
}

async function doLogout() {
  try { await api("POST", "/api/auth/logout"); } catch { /* офлайн — всё равно выходим локально */ }
  state.me = null;
  store.del("kh.me");
  showLogin();
}

// ---------- Справочники ----------
async function loadCatalog() {
  try {
    const [v, f, c] = await Promise.all([
      api("GET", "/api/vehicles"), api("GET", "/api/fields"), api("GET", "/api/client-config"),
    ]);
    if (v.ok && f.ok) {
      state.vehicles = v.data;
      state.fields = f.data;
      if (c.ok) state.config = c.data;
      store.set("kh.catalog", { vehicles: v.data, fields: f.data, config: state.config });
      return;
    }
  } catch { /* офлайн — берём из кэша */ }
  const cached = store.get("kh.catalog");
  if (cached) {
    state.vehicles = cached.vehicles;
    state.fields = cached.fields;
    if (cached.config) state.config = cached.config;
  }
}

// ---------- Форма рейса (ZER-1..7) ----------
function renderVehicleButtons() {
  const selected = selectedVehicleId();
  $("vehicleButtons").innerHTML = state.vehicles.map((v) => `
    <input type="radio" name="vehicle" id="veh-${v.id}" value="${v.id}" ${v.id === selected ? "checked" : ""}>
    <label for="veh-${v.id}"><b>${esc(v.name)}</b><small>${v.tare_kg ? `${t("tare")} ${fmtKg(v.tare_kg)} ${t("kg")}` : "—"}</small></label>
  `).join("");
}

function renderFieldSelect() {
  const sel = $("fieldSelect");
  const current = sel.value;
  sel.innerHTML = `<option value="">${esc(t("choose_field"))}</option>` +
    state.fields.map((f) => `<option value="${f.id}">${esc(f.name)}${f.crop ? ` · ${esc(f.crop)}` : ""}</option>`).join("");
  sel.value = current;
}

function selectedVehicleId() {
  const r = document.querySelector('input[name="vehicle"]:checked');
  return r ? Number(r.value) : null;
}

function syncTareFromVehicle() {
  const v = state.vehicles.find((x) => x.id === selectedVehicleId());
  const input = $("tareInput");
  if (!state.tareManual) {
    input.value = v && v.tare_kg ? v.tare_kg : "";
  }
  const noTare = v && !v.tare_kg;
  input.readOnly = !(state.tareManual || noTare);
  $("tareEditBtn").hidden = state.tareManual || noTare;
  $("tareHint").textContent = noTare ? t("tare_not_set") : state.tareManual ? t("tare_manual") : t("tare_from_vehicle");
  recalcNetto();
}

const parseKg = (s) => (/^\d+$/.test(String(s).trim()) ? Number(s) : NaN);

function recalcNetto() {
  const g = parseKg($("grossInput").value);
  const ta = parseKg($("tareInput").value);
  const out = $("nettoOut");
  out.classList.remove("bad");
  if (Number.isFinite(g) && Number.isFinite(ta)) {
    if (g > ta) out.textContent = `${fmtKg(g - ta)} ${t("kg")}`;
    else { out.textContent = t("tare_ge_gross"); out.classList.add("bad"); }
  } else {
    out.textContent = `— ${t("kg")}`;
  }
}

function clearErrors(form) {
  form.querySelectorAll(".invalid").forEach((el) => el.classList.remove("invalid"));
  form.querySelectorAll("[data-error-for]").forEach((el) => { el.textContent = ""; });
  $("formError").textContent = "";
}

function showFieldError(field, msg) {
  const map = { vehicle_id: "vehicleButtons", field_id: "fieldSelect", gross_kg: "grossInput", tare_kg: "tareInput" };
  const el = $(map[field]);
  if (el) el.classList.add("invalid");
  const p = document.querySelector(`[data-error-for="${field}"]`);
  if (p) p.textContent = msg;
}

function clearFieldError(field) {
  const map = { vehicle_id: "vehicleButtons", field_id: "fieldSelect", gross_kg: "grossInput", tare_kg: "tareInput" };
  $(map[field])?.classList.remove("invalid");
  const p = document.querySelector(`[data-error-for="${field}"]`);
  if (p) p.textContent = "";
}

function validateTrip() {
  const errors = {};
  const vehicle_id = selectedVehicleId();
  const field_id = Number($("fieldSelect").value) || null;
  const gross = parseKg($("grossInput").value);
  const tare = parseKg($("tareInput").value);
  if (!vehicle_id) errors.vehicle_id = t("unknown_vehicle");
  if (!field_id) errors.field_id = t("unknown_field");
  if ($("grossInput").value.trim() === "") errors.gross_kg = t("gross_required");
  else if (!(gross > 0 && gross <= 100000)) errors.gross_kg = t("positive_number");
  if (!(tare > 0 && tare <= 100000)) errors.tare_kg = vehicle_id ? t("tare_missing") : t("required");
  else if (gross > 0 && tare >= gross) errors.gross_kg = t("tare_ge_gross");
  return { errors, body: { vehicle_id, field_id, gross_kg: gross, tare_kg: tare } };
}

// ---------- Вес с фото табло: ИИ на телефоне (#63, ADR-004) ----------
function ocrModel() {
  if (!state.ocrModel) {
    state.ocrModel = fetch("/ocr-model.json").then((r) => {
      if (!r.ok) throw new Error("model");
      return r.json();
    }).then(ScaleOCR.loadModel);
    state.ocrModel.catch(() => { state.ocrModel = null; });
  }
  return state.ocrModel;
}

// Фото → {w, h, data}. Поворот по EXIF делает браузер; очень большие фото сначала уменьшаем до 2560 px.
async function readPhoto(file) {
  const bmp = await createImageBitmap(file, { imageOrientation: "from-image" });
  const k = Math.min(1, 2560 / bmp.width);
  const c = document.createElement("canvas");
  c.width = Math.round(bmp.width * k);
  c.height = Math.round(bmp.height * k);
  const ctx = c.getContext("2d", { willReadFrequently: true });
  ctx.drawImage(bmp, 0, 0, c.width, c.height);
  bmp.close?.();
  return { canvas: c, img: { w: c.width, h: c.height, data: ctx.getImageData(0, 0, c.width, c.height).data } };
}

function showOcr(text, ok, canvas, box) {
  const panel = $("ocrResult");
  $("ocrUse").hidden = true;
  panel.hidden = false;
  panel.classList.toggle("fail", !ok);
  $("ocrText").textContent = text;
  const pv = $("ocrPreview");
  const ctx = pv.getContext("2d");
  ctx.fillStyle = "#000";
  ctx.fillRect(0, 0, pv.width, pv.height);
  if (canvas) {
    // в превью – то место кадра, где модель нашла табло (координаты box даны для кадра не шире 1280 px)
    const k = canvas.width > 1280 ? canvas.width / 1280 : 1;
    const [x0, y0, x1, y1] = box ? box.map((v) => v * k) : [0, 0, canvas.width, canvas.height];
    const s = Math.min(pv.width / (x1 - x0), pv.height / (y1 - y0));
    const w = (x1 - x0) * s, h = (y1 - y0) * s;
    ctx.drawImage(canvas, x0, y0, x1 - x0, y1 - y0, (pv.width - w) / 2, (pv.height - h) / 2, w, h);
  }
}

// Подставить вес в поле (сразу при высокой уверенности или по кнопке «Подставить»)
function applyOcr(r) {
  $("grossInput").value = String(r.weight);
  clearFieldError("gross_kg");
  recalcNetto();
  state.ocr = { weight: r.weight, conf: r.conf };
}

function hideOcr() {
  state.ocr = null;
  $("ocrResult").hidden = true;
}

async function onPhoto() {
  const file = $("photoInput").files[0];
  $("photoInput").value = "";                 // чтобы то же фото можно было выбрать ещё раз
  if (!file) return;
  const btn = $("photoBtn");
  btn.disabled = true;
  btn.lastElementChild.textContent = t("photo_busy");
  await new Promise((r) => requestAnimationFrame(() => setTimeout(r)));   // дать отрисоваться «Распознаю…»
  try {
    const [model, photo] = await Promise.all([ocrModel(), readPhoto(file)]);
    const r = ScaleOCR.recognize(model, photo.img);
    // два порога (ADR-004): ≥ conf_threshold – вес подставляется сам; ≥ suggest_threshold – показываем догадку,
    // подставляется только по нажатию «Подставить»; ниже – просим ввести вручную
    const auto = model.conf_threshold ?? 0.999, suggest = model.suggest_threshold ?? auto;
    if (!r.found) {
      showOcr(t("ocr_nodisplay"), false, photo.canvas, null);
    } else if (!r.weight || r.weight > 100000 || r.conf < suggest) {
      showOcr(t("ocr_fail"), false, photo.canvas, r.box);
    } else if (r.conf < auto) {
      showOcr(t("ocr_suggest", fmtKg(r.weight), Math.floor(r.conf * 100)), true, photo.canvas, r.box);
      const use = $("ocrUse");
      use.textContent = t("ocr_use", fmtKg(r.weight));
      use.hidden = false;
      use.onclick = () => {
        applyOcr(r);
        use.hidden = true;
        $("ocrText").textContent = t("ocr_ok", fmtKg(r.weight), Math.floor(r.conf * 100));
      };
    } else {
      applyOcr(r);
      showOcr(t("ocr_ok", fmtKg(r.weight), Math.floor(r.conf * 100)), true, photo.canvas, r.box);
    }
  } catch {
    showOcr(t("ocr_error"), false, null, null);
  } finally {
    btn.disabled = false;
    btn.lastElementChild.textContent = t("photo_btn");
  }
}

// ---------- Проверка веса (ADR-003, #61) ----------
// Нетто сегодняшних рейсов машины: и принятые сервером, и ещё не отправленные с телефона.
function todayNets(vehicleId) {
  const today = localDate(new Date());
  const serverIds = new Set(state.serverTrips.map((x) => x.id));
  return [
    ...state.serverTrips.filter((x) => x.vehicle_id === vehicleId).map((x) => x.net_kg),
    ...state.outbox
      .filter((x) => x.status === "pending" && !serverIds.has(x.id) && x.body.vehicle_id === vehicleId
        && localDate(new Date(x.body.weighed_at)) === today)
      .map((x) => x.body.gross_kg - x.body.tare_kg),
  ];
}

function weightWarningText(w, vehicleName) {
  const more = w.deviationPct > 0;
  return w.basis === "today"
    ? t("wc_today", fmtKg(w.net), vehicleName, fmtKg(w.lo), fmtKg(w.hi), more)
    : t("wc_season", fmtKg(w.net), vehicleName, fmtKg(w.median), more);
}

// Показывает предупреждение; true – весовщик подтвердил вес, false – пошёл исправлять.
function askWeight(w, vehicleName) {
  const dlg = $("weightDialog");
  $("weightText").textContent = weightWarningText(w, vehicleName);
  $("weightBasis").textContent = w.basis === "today" ? t("wc_basis_today", w.trips) : t("wc_basis_season");
  return new Promise((resolve) => {
    const done = (ok) => {
      $("weightOk").onclick = $("weightFix").onclick = dlg.oncancel = null;
      dlg.close();
      resolve(ok);
    };
    $("weightOk").onclick = () => done(true);
    $("weightFix").onclick = () => done(false);
    dlg.oncancel = (e) => { e.preventDefault(); done(false); };
    dlg.showModal();
    $("weightFix").focus();   // по умолчанию – «Исправить», чтобы Enter не подтверждал вес не глядя
  });
}

async function saveTrip(e) {
  e.preventDefault();
  const form = $("tripForm");
  clearErrors(form);
  const { errors, body } = validateTrip();
  const keys = Object.keys(errors);
  if (keys.length) {
    keys.forEach((k) => showFieldError(k, errors[k]));   // данные в форме сохраняются (ZER-1)
    const first = { vehicle_id: "vehicleButtons", field_id: "fieldSelect", gross_kg: "grossInput", tare_kg: "tareInput" }[keys[0]];
    (first === "vehicleButtons" ? document.querySelector('input[name="vehicle"]') : $(first))?.focus();
    return;
  }

  const vehicleName = state.vehicles.find((v) => v.id === body.vehicle_id)?.name;
  let weight = {};
  if (state.config.weight_check && window.WeightCheck) {
    const w = WeightCheck.checkWeight({
      net: body.gross_kg - body.tare_kg,
      todayNets: todayNets(body.vehicle_id),
      seasonMedian: state.vehicles.find((v) => v.id === body.vehicle_id)?.median_net_kg,
      thresholdPct: state.config.weight_check_threshold_pct,
    });
    if (w) {
      if (!(await askWeight(w, vehicleName))) {
        $("grossInput").focus();
        $("grossInput").select();
        return;                                   // данные в форме остаются, весовщик исправляет брутто
      }
      const ru = state.lang;
      state.lang = "ru";                          // в базу пишем текст по-русски, чтобы отчёт был единым
      weight = { weight_warning: weightWarningText(w, vehicleName), weight_confirmed: true };
      state.lang = ru;
    }
  }

  const item = {
    id: uuid(),
    body: {
      ...body, ...weight, weighed_at: new Date().toISOString(),
      // что распознал ИИ с фото – чтобы видеть, как часто весовщик исправляет модель (мониторинг, ADR-004)
      ...(state.ocr ? { gross_ocr_kg: state.ocr.weight, ocr_conf: Math.round(state.ocr.conf * 1000) / 1000 } : {}),
    },   // время фиксируется автоматически (ZER-4)
    vehicle_name: vehicleName,
    field_name: state.fields.find((f) => f.id === body.field_id)?.name,
    status: "pending",
  };
  const btn = form.querySelector("button[type=submit]");
  btn.disabled = true;
  try {
    await Outbox.put(item);   // сначала на телефон — запись не теряется при пропадании связи
    // Сбрасываем брутто и машину; поле оставляем — машины обычно возят с одного поля подряд
    $("grossInput").value = "";
    hideOcr();
    document.querySelectorAll('input[name="vehicle"]').forEach((r) => { r.checked = false; });
    state.tareManual = false;
    syncTareFromVehicle();
    await refreshOutbox();
    await flush();
    const stillPending = state.outbox.find((x) => x.id === item.id);
    if (!stillPending) toast(t("trip_saved"));
    else if (stillPending.status === "rejected") toast(t(stillPending.error || "validation_error"));
    else toast(t("trip_saved_offline"));
  } finally {
    btn.disabled = false;
  }
}

// ---------- Синхронизация ----------
let flushing = false;
async function flush() {
  if (flushing) return;
  flushing = true;
  let sent = 0;
  try {
    const items = (await Outbox.all()).filter((x) => x.status === "pending");
    for (const item of items) {
      let r;
      try { r = await api("PUT", `/api/trips/${item.id}`, item.body); } catch { break; }  // нет связи — ждём
      if (r.ok) { await Outbox.remove(item.id); sent++; continue; }
      if (r.status === 401 || r.status >= 500) break;
      // 4xx: сервер не принял данные — помечаем, чтобы не отправлять бесконечно
      await Outbox.put({ ...item, status: "rejected", error: r.data?.code || "validation_error" });
    }
  } finally {
    flushing = false;
  }
  await refreshOutbox();
  if (sent) await refreshToday();
}

async function refreshOutbox() {
  try { state.outbox = await Outbox.all(); } catch { state.outbox = []; }
  renderPill();
  renderTripLog();
}

function renderPill() {
  const pill = $("syncPill");
  if (!pill) return;
  const pending = state.outbox.filter((x) => x.status === "pending").length;
  pill.className = "pill " + (state.online ? "online" : "offline");
  pill.textContent = pending ? t("pending_count", pending) : state.online ? t("online") : t("offline");
}

// ---------- Рейсы сегодня (ZER-8, ZER-10) ----------
async function refreshToday() {
  try {
    const r = await api("GET", "/api/trips");
    if (r.ok) state.serverTrips = r.data.trips;
  } catch { /* офлайн — показываем что есть */ }
  renderTripLog();
}

function renderTripLog() {
  const today = localDate(new Date());
  const serverIds = new Set(state.serverTrips.map((x) => x.id));
  const rows = [
    ...state.serverTrips.map((x) => ({ ...x, kind: "server", sortKey: x.weighed_at })),
    ...state.outbox
      .filter((x) => !serverIds.has(x.id) && localDate(new Date(x.body.weighed_at)) === today)
      .map((x) => ({
        id: x.id, kind: x.status, sortKey: x.body.weighed_at,
        weighed_local: hhmm(new Date(x.body.weighed_at)),
        vehicle_name: x.vehicle_name, field_name: x.field_name,
        net_kg: x.body.gross_kg - x.body.tare_kg,
        weight_confirmed: x.body.weight_confirmed,
        gross_ocr_kg: x.body.gross_ocr_kg,
      })),
  ].sort((a, b) => a.sortKey.localeCompare(b.sortKey));

  $("tripLog").innerHTML = rows.map((r, i) => {
    const badge = r.kind === "pending" ? `<span class="badge pending">${esc(t("pending"))}</span>`
      : r.kind === "rejected" ? `<span class="badge rejected">${esc(t("rejected"))}</span>`
      : r.is_corrected ? `<span class="badge corrected" title="${esc(t("corrected"))}">${esc(t("corrected"))}</span>`
      : r.weight_confirmed ? `<span class="badge confirmed">${esc(t("wc_confirmed"))}</span>`
      : r.gross_ocr_kg != null ? `<span class="badge confirmed">${esc(t("ocr_badge"))}</span>` : "";
    return `<tr data-id="${r.id}" data-kind="${r.kind}" class="${r.kind}" tabindex="0">
      <td>${i + 1}</td><td>${esc(r.weighed_local)}</td><td>${esc(r.vehicle_name)}</td>
      <td>${esc(r.field_name)}</td><td class="num">${fmtKg(r.net_kg)}${badge}</td></tr>`;
  }).join("");
  $("tripLogEmpty").hidden = rows.length > 0;
  $("todayCount").textContent = rows.length ? `· ${t("trips_count", rows.length)}` : "";
}

async function onTripRowActivate(row) {
  const id = row.dataset.id;
  const kind = row.dataset.kind;
  if (kind === "pending") { toast(t("pending_cannot_edit")); return; }
  if (kind === "rejected") {
    const item = state.outbox.find((x) => x.id === id);
    if (confirm(`${t("rejected_delete")}\n\n${t(item?.error || "validation_error")}`)) {
      await Outbox.remove(id);
      await refreshOutbox();
    }
    return;
  }
  if (!state.online) { toast(t("edit_needs_online")); return; }
  openEdit(state.serverTrips.find((x) => x.id === id));
}

// ---------- Исправление (ZER-9) ----------
function openEdit(trip) {
  if (!trip) return;
  state.editing = trip;
  $("editVehicle").innerHTML = state.vehicles.map((v) => `<option value="${v.id}">${esc(v.name)}</option>`).join("");
  $("editField").innerHTML = state.fields.map((f) => `<option value="${f.id}">${esc(f.name)}</option>`).join("");
  $("editVehicle").value = trip.vehicle_id;
  $("editField").value = trip.field_id;
  $("editGross").value = trip.gross_kg;
  $("editTare").value = trip.tare_kg;
  $("editMeta").textContent = `${trip.weighed_local} · ${trip.vehicle_name} · ${trip.field_name}`;
  $("editError").textContent = "";
  recalcEdit();
  $("editDialog").showModal();
}

function recalcEdit() {
  const g = parseKg($("editGross").value), ta = parseKg($("editTare").value);
  $("editNetto").textContent = Number.isFinite(g) && Number.isFinite(ta) && g > ta ? `${fmtKg(g - ta)} ${t("kg")}` : "—";
}

async function saveEdit(e) {
  e.preventDefault();
  const trip = state.editing;
  const g = parseKg($("editGross").value), ta = parseKg($("editTare").value);
  if (!(g > 0) || !(ta > 0)) { $("editError").textContent = t("positive_number"); return; }
  if (ta >= g) { $("editError").textContent = t("tare_ge_gross"); return; }
  const next = { vehicle_id: Number($("editVehicle").value), field_id: Number($("editField").value), gross_kg: g, tare_kg: ta };
  const patch = Object.fromEntries(Object.entries(next).filter(([k, v]) => trip[k] !== v));
  if (!Object.keys(patch).length) { $("editDialog").close(); return; }
  try {
    const r = await api("PATCH", `/api/trips/${trip.id}`, patch);
    if (!r.ok) { $("editError").textContent = t(r.data?.code || "server"); return; }
    $("editDialog").close();
    toast(t("trip_corrected"));
    await refreshToday();
  } catch {
    $("editError").textContent = t("edit_needs_online");
  }
}

// ---------- Итог дня (ZER-11..13) ----------
function barRows(items, kind) {
  const max = Math.max(1, ...items.map((x) => x.net_kg));
  return items.map((x) => `
    <div class="bar-row ${x.trips ? "" : "zero"}">
      <span class="name">${esc(x.name)}</span>
      <div class="bar-track" aria-hidden="true"><div class="bar-fill" style="width:${(x.net_kg / max * 100).toFixed(0)}%"></div></div>
      <span class="val num">${x.trips ? `${fmtKg(x.net_kg)} ${t("kg")}<small>${esc(t("trips_count", x.trips))}</small>`
        : (kind === "field" ? esc(t("no_trips_short")) : `0 ${t("kg")}<small>${esc(t("trips_count", 0))}</small>`)}</span>
    </div>`).join("");
}

async function loadDay() {
  const date = $("dayDate").value || localDate(new Date());
  try {
    const r = await api("GET", `/api/summary/day?date=${date}`);
    if (!r.ok) return;
    const s = r.data;
    $("dayTotal").textContent = fmtT(s.net_kg);
    $("dayTrips").textContent = `${t("trips_count", s.trips)} · ${fmtKg(s.net_kg)} ${t("kg")}`;
    $("byVehicle").innerHTML = barRows(s.by_vehicle, "vehicle");
    $("byField").innerHTML = barRows(s.by_field, "field");
  } catch {
    $("dayTrips").textContent = t("network");
  }
  const pending = state.outbox.filter((x) => localDate(new Date(x.body.weighed_at)) === date).length;
  $("dayPending").hidden = !pending;
  $("dayPending").textContent = pending ? t("pending_note", pending) : "";
}

// ---------- Сезон ----------
function seasonRows(items) {
  return items.map((x) => `<tr><td>${esc(x.name)}</td><td class="num">${x.trips}</td><td class="num">${fmtT(x.net_kg)}</td></tr>`).join("");
}

async function loadSeason() {
  const year = Number($("seasonYear").value) || new Date().getFullYear();
  try {
    const r = await api("GET", `/api/summary/season?year=${year}`);
    if (!r.ok) return;
    $("seasonTotal").textContent = fmtT(r.data.net_kg);
    $("seasonFields").innerHTML = seasonRows(r.data.by_field);
    $("seasonVehicles").innerHTML = seasonRows(r.data.by_vehicle);
  } catch { /* офлайн */ }
}

// ---------- Машины: тара (администратор) ----------
function renderVehicleTare() {
  $("vehicleTareList").innerHTML = state.vehicles.map((v) => `
    <form class="tare-item" data-vehicle="${v.id}">
      <label for="tare-${v.id}"><b>${esc(v.name)}</b></label>
      <input id="tare-${v.id}" type="number" inputmode="numeric" min="1" step="1" value="${v.tare_kg ?? ""}" aria-label="${esc(t("tare"))}, ${esc(t("kg"))}">
      <button class="link-btn" type="submit">${esc(t("save"))}</button>
    </form>`).join("");
}

async function saveVehicleTare(form) {
  const id = Number(form.dataset.vehicle);
  const value = parseKg(form.querySelector("input").value);
  if (!(value > 0)) { toast(t("positive_number")); return; }
  try {
    const r = await api("PATCH", `/api/vehicles/${id}`, { tare_kg: value });
    if (!r.ok) { toast(t(r.data?.code || "server")); return; }
    await loadCatalog();
    renderAll();
    toast(`${r.data.name}: ${t("saved")}`);
  } catch { toast(t("network")); }
}

// ---------- Вкладки ----------
function switchTab(name) {
  state.tab = name;
  document.querySelectorAll("nav button").forEach((b) => {
    const on = b.dataset.tab === name;
    b.classList.toggle("active", on);
    b.setAttribute("aria-selected", on);
  });
  document.querySelectorAll("main section").forEach((s) => s.classList.toggle("active", s.id === name));
  if (name === "day") loadDay();
  if (name === "season") loadSeason();
  if (name === "entry") refreshToday();
  if (name === "vehicles") renderVehicleTare();
}

function renderAll() {
  if ($("appView").hidden) return;
  renderVehicleButtons();
  renderFieldSelect();
  syncTareFromVehicle();
  renderTripLog();
  renderPill();
  if (state.tab === "day") loadDay();
  if (state.tab === "season") loadSeason();
  if (state.tab === "vehicles") renderVehicleTare();
}

// ---------- Запуск ----------
async function startApp() {
  showApp();
  await loadCatalog();
  await refreshOutbox();
  applyI18n();
  await refreshToday();
  flush();
}

async function boot() {
  applyI18n();
  $("dayDate").value = localDate(new Date());
  $("seasonYear").value = new Date().getFullYear();
  const tick = () => { $("nowTime").textContent = hhmm(new Date()); };
  tick(); setInterval(tick, 15000);

  try {
    const r = await api("GET", "/api/auth/me");
    if (r.ok) { state.me = r.data; store.set("kh.me", r.data); await startApp(); }
    else showLogin();
  } catch {
    // Нет связи: если раньше уже входили — работаем офлайн
    if (state.me) await startApp();
    else showLogin(t("network"));
  }
}

// ---------- События ----------
document.addEventListener("DOMContentLoaded", () => {
  $("loginForm").addEventListener("submit", doLogin);
  $("logoutBtn").addEventListener("click", doLogout);
  document.querySelectorAll(".lang-toggle").forEach((b) => b.addEventListener("click", toggleLang));
  document.querySelectorAll("nav button").forEach((b) => b.addEventListener("click", () => switchTab(b.dataset.tab)));

  $("tripForm").addEventListener("submit", saveTrip);
  $("vehicleButtons").addEventListener("change", () => {
    clearFieldError("vehicle_id");
    clearFieldError("tare_kg");
    syncTareFromVehicle();
  });
  $("fieldSelect").addEventListener("change", () => clearFieldError("field_id"));
  $("grossInput").addEventListener("input", () => { clearFieldError("gross_kg"); recalcNetto(); });
  $("tareInput").addEventListener("input", () => { clearFieldError("tare_kg"); clearFieldError("gross_kg"); recalcNetto(); });
  $("photoBtn").addEventListener("click", () => $("photoInput").click());
  $("photoInput").addEventListener("change", onPhoto);
  $("tareEditBtn").addEventListener("click", () => {
    state.tareManual = true;
    syncTareFromVehicle();
    $("tareInput").focus();
    $("tareInput").select();
  });

  $("tripLog").addEventListener("click", (e) => { const row = e.target.closest("tr[data-id]"); if (row) onTripRowActivate(row); });
  $("tripLog").addEventListener("keydown", (e) => {
    const row = e.target.closest("tr[data-id]");
    if (row && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); onTripRowActivate(row); }
  });

  $("editForm").addEventListener("submit", saveEdit);
  $("editCancel").addEventListener("click", () => $("editDialog").close());
  ["editGross", "editTare"].forEach((id) => $(id).addEventListener("input", recalcEdit));

  $("dayDate").addEventListener("change", loadDay);
  $("seasonYear").addEventListener("change", loadSeason);
  $("vehicleTareList").addEventListener("submit", (e) => { e.preventDefault(); saveVehicleTare(e.target); });

  window.addEventListener("online", () => { setOnline(true); flush(); });
  window.addEventListener("offline", () => setOnline(false));
  document.addEventListener("visibilitychange", () => { if (!document.hidden && state.me) { flush(); refreshToday(); } });
  setInterval(() => { if (state.me) flush(); }, 20000);

  if ("serviceWorker" in navigator) navigator.serviceWorker.register("/sw.js").catch(() => {});
  boot();
});
