const API = "api/prescan";
const TOKEN_KEY = "prescan_token";
const GUIDES = {
  1: "画面のある面です。画面を消して上に向けて置き、真上から端末全体を撮ってください。",
  2: "画面の裏の面です。裏返して置き、真上から端末全体を撮ってください。",
  3: "画面を自分に向けて持ったときの上の縁です。縁を正面から撮ってください。",
  4: "画面を自分に向けて持ったときの下の縁（充電口のある縁）です。縁を正面から撮ってください。",
  5: "画面を自分に向けて持ったときの左の縁です。縁を正面から撮ってください。ボタンがあれば写るようにします。",
  6: "画面を自分に向けて持ったときの右の縁です。縁を正面から撮ってください。ボタンがあれば写るようにします。",
};

const FACE_SUBS = {
  1: "画面のある面",
  2: "画面の裏の面",
  3: "上の縁",
  4: "下の縁（充電口）",
  5: "左の縁",
  6: "右の縁",
};

const PARENT = {
  "SC-03": "SC-01",
  "SC-04": "SC-03",
  "SC-05": "SC-04",
  "SC-06": "SC-05",
  "SC-07": "SC-06",
  "SC-08": "SC-07",
  "SC-10": "SC-06",
  "SC-11": "SC-06",
  "SC-12": "SC-06",
  "SC-15": "SC-12",
  "SC-16": "SC-01",
};

const state = {
  catalog: null,
  appraisal: null,
  inputKey: null,
  mode: "scan",
  slot: null,
  blob: null,
  memToken: null,
  busy: false,
  current: null,
  armed: false,
  skipPop: false,
  thumbs: {},
};

function el(id) {
  return document.getElementById(id);
}

function show(id) {
  let section = null;
  document.querySelectorAll("section").forEach((s) => {
    s.hidden = s.id !== id;
    if (s.id === id) section = s;
  });
  state.current = id;
  el("screen-title").textContent = section.dataset.title;
  el("screen-badge").textContent = id;
  el("btn-back").hidden = !PARENT[id] || id === "SC-16";
  const step = Number(section.dataset.step || 0);
  el("steps").hidden = !step;
  el("steps").querySelectorAll("li").forEach((li) => {
    const n = Number(li.dataset.step);
    li.classList.toggle("current", n === step);
    li.classList.toggle("done", n < step);
  });
  if (id !== "SC-01" && !state.armed) {
    history.pushState({ prescan: true }, "");
    state.armed = true;
  }
  window.scrollTo(0, 0);
}

function goBack() {
  const parent = state.current === "SC-12" && state.mode === "info" ? "SC-05" : PARENT[state.current];
  if (!parent) return;
  clearErrors();
  if (parent === "SC-01") {
    el("resume-box").hidden = !loadToken();
    if (state.armed) {
      state.armed = false;
      state.skipPop = true;
      history.back();
    }
  }
  if (parent === "SC-06") renderSlots();
  if (parent === "SC-07") el("in-photo").value = "";
  show(parent);
}

function onBrowserBack() {
  if (state.skipPop) {
    state.skipPop = false;
    return;
  }
  state.armed = false;
  if (state.busy || state.current === "SC-09") {
    show(state.current);
    return;
  }
  if (PARENT[state.current]) goBack();
}

function loadToken() {
  try {
    return localStorage.getItem(TOKEN_KEY) || state.memToken;
  } catch (e) {
    return state.memToken;
  }
}

function saveToken(token) {
  state.memToken = token;
  try {
    if (token) localStorage.setItem(TOKEN_KEY, token);
    else localStorage.removeItem(TOKEN_KEY);
  } catch (e) {}
}

async function api(path, { method = "GET", json, body, contentType } = {}) {
  const headers = {};
  const token = loadToken();
  if (token) headers["X-Prescan-Token"] = token;
  let payload = body;
  if (json !== undefined) {
    headers["Content-Type"] = "application/json";
    payload = JSON.stringify(json);
  } else if (contentType) {
    headers["Content-Type"] = contentType;
  }
  let res;
  try {
    res = await fetch(API + path, { method, headers, body: payload, cache: "no-store" });
  } catch (e) {
    throw { code: "NETWORK", message: "送信できませんでした。通信を確認してください" };
  }
  let data = null;
  try {
    data = await res.json();
  } catch (e) {}
  if (!res.ok) {
    throw (data && data.detail) || { code: "ERR-15", message: "保存できませんでした。もう一度お試しください" };
  }
  return data;
}

function clearErrors() {
  document.querySelectorAll("small[id^='err-']").forEach((s) => {
    s.hidden = true;
    s.textContent = "";
  });
  el("global-error").hidden = true;
  el("global-restart").hidden = true;
}

function showError(err) {
  if (err && err.code === "ERR-17") {
    saveToken(null);
    el("global-error").textContent = err.message;
    el("global-error").hidden = false;
    el("global-restart").hidden = false;
    return;
  }
  const target = err && err.field ? el("err-" + err.field) : null;
  if (target) {
    target.textContent = err.message;
    target.hidden = false;
    return;
  }
  el("global-error").textContent = (err && err.message) || "うまくいきませんでした。もう一度お試しください";
  el("global-error").hidden = false;
}

async function run(task) {
  if (state.busy) return;
  state.busy = true;
  clearErrors();
  try {
    await task();
  } catch (err) {
    showError(err);
  } finally {
    state.busy = false;
  }
}

function option(value, label) {
  const o = document.createElement("option");
  o.value = value;
  o.textContent = label;
  return o;
}

function fillSeries() {
  const sel = el("in-series");
  sel.replaceChildren(option("", "選んでください"));
  state.catalog.series.forEach((s) => sel.appendChild(option(s.key, s.name)));
  fillModels();
}

function currentSeries() {
  return state.catalog.series.find((s) => s.key === el("in-series").value);
}

function currentModel() {
  const s = currentSeries();
  return s ? s.models.find((m) => m.key === el("in-model").value) : null;
}

function fillModels() {
  const sel = el("in-model");
  sel.replaceChildren(option("", "選んでください"));
  const s = currentSeries();
  if (s) s.models.forEach((m) => sel.appendChild(option(m.key, m.name)));
  fillStorages();
}

function fillStorages() {
  const sel = el("in-storage");
  sel.replaceChildren(option("", "選んでください"));
  const m = currentModel();
  if (m) m.storages.forEach((st) => sel.appendChild(option(String(st.gb), st.label)));
  if (m && m.storages.length === 1) sel.value = String(m.storages[0].gb);
}

function fillSymptoms() {
  const box = el("symptom-list");
  box.replaceChildren();
  state.catalog.symptoms.forEach((s) => {
    const label = document.createElement("label");
    label.className = "check-item";
    const cb = document.createElement("input");
    cb.type = "checkbox";
    cb.value = s.code;
    cb.name = "symptom";
    const text = document.createElement("span");
    text.textContent = s.label;
    label.append(cb, text);
    box.appendChild(label);
    if (s.code === "OTHER") {
      const detail = document.createElement("div");
      detail.id = "other-box";
      detail.className = "other-box";
      detail.hidden = true;
      const dl = document.createElement("label");
      dl.className = "field-label";
      dl.htmlFor = "in-other";
      dl.textContent = "どんな不具合ですか";
      const ta = document.createElement("textarea");
      ta.id = "in-other";
      ta.className = "input";
      ta.rows = 3;
      ta.maxLength = 200;
      ta.placeholder = "例：充電ケーブルをさしても充電されない";
      const err = document.createElement("small");
      err.id = "err-other";
      err.className = "field-error";
      err.hidden = true;
      detail.append(dl, ta, err);
      box.appendChild(detail);
      cb.addEventListener("change", () => {
        detail.hidden = !cb.checked;
        if (cb.checked) ta.focus();
      });
    }
  });
}

function otherText() {
  return selectedSymptoms().includes("OTHER") ? el("in-other").value.trim() : "";
}

function checkSymptoms() {
  if (selectedSymptoms().includes("OTHER") && !otherText()) {
    el("err-other").textContent = "どんな不具合か入れてください";
    el("err-other").hidden = false;
    return false;
  }
  return true;
}

function checkInput() {
  let ok = true;
  const fail = (field, message) => {
    el("err-" + field).textContent = message;
    el("err-" + field).hidden = false;
    ok = false;
  };
  if (!currentModel()) fail("model", "機種を選んでください");
  if (!el("in-storage").value) fail("storage", "容量を選んでください");
  if (!el("in-color").value.trim()) fail("color", "色を入れてください");
  return ok;
}

function selectedSymptoms() {
  return [...document.querySelectorAll("input[name='symptom']:checked")].map((c) => c.value);
}

function inputKey() {
  return JSON.stringify([el("in-model").value, el("in-storage").value, el("in-color").value.trim(), selectedSymptoms(), otherText()]);
}

function prefillInput() {
  const a = state.appraisal;
  for (const s of state.catalog.series) {
    const m = s.models.find((x) => x.name === a.model_name);
    if (m) {
      el("in-series").value = s.key;
      fillModels();
      el("in-model").value = m.key;
      fillStorages();
      el("in-storage").value = String(a.capacity_gb);
      break;
    }
  }
  el("in-color").value = a.color;
  document.querySelectorAll("input[name='symptom']").forEach((c) => {
    c.checked = a.symptom_codes.includes(c.value);
  });
  el("in-other").value = a.other_text || "";
  el("other-box").hidden = !a.symptom_codes.includes("OTHER");
  state.inputKey = inputKey();
}

async function createAppraisal() {
  if (!checkSymptoms()) return;
  const a = state.appraisal;
  if (a && !a.application_no && state.inputKey === inputKey()) {
    await afterInput();
    return;
  }
  const taken = a && !a.application_no && Object.values(a.photos).some((p) => p.attempt > 0);
  if (taken && !window.confirm("入力を変えたので、撮った写真は使えなくなります。新しく査定をはじめますか？")) return;
  const symptoms = selectedSymptoms();
  const res = await api("/appraisals", {
    method: "POST",
    json: {
      model_key: el("in-model").value,
      storage_gb: Number(el("in-storage").value),
      color: el("in-color").value.trim(),
      symptoms,
      other_text: otherText(),
    },
  });
  saveToken(res.token);
  state.appraisal = res.appraisal;
  state.inputKey = inputKey();
  state.thumbs = {};
  await afterInput();
}

async function afterInput() {
  if (state.mode === "info") {
    state.appraisal = await api("/appraisal");
    renderResult();
    show("SC-12");
    return;
  }
  renderSlots();
  show("SC-06");
}

async function skipScan() {
  state.mode = "info";
  state.appraisal = await api("/appraisal");
  renderResult();
  show("SC-12");
}

function qualityPill(p) {
  if (!p.attempt) return ["未撮影", ""];
  if (p.quality === "DARK") return ["暗い・撮り直し", "warn"];
  if (p.quality === "BLURRY") return ["ぶれ・撮り直し", "warn"];
  if (p.quality === "RETAKE") return ["撮り直し", "warn"];
  return ["撮影済み", "ok"];
}

function faceSvg(slot, size) {
  const P = "#1b365d";
  const L = "#e8eff7";
  const body = `<rect x="14" y="6" width="32" height="88" rx="6" fill="${slot === 2 ? L : "#ffffff"}" stroke="#52606d" stroke-width="2"/>`;
  let mark = "";
  if (slot === 1) {
    mark = `<rect x="18" y="12" width="24" height="76" rx="2" fill="${P}"/><rect x="26" y="15" width="8" height="3" rx="1.5" fill="#ffffff"/>`;
  } else if (slot === 2) {
    mark = `<rect x="18" y="11" width="13" height="13" rx="3" fill="${P}"/><circle cx="22" cy="15" r="1.8" fill="#ffffff"/><circle cx="22" cy="20" r="1.8" fill="#ffffff"/><circle cx="27" cy="17.5" r="1.8" fill="#ffffff"/>`;
  } else {
    const screen = `<rect x="18" y="12" width="24" height="76" rx="2" fill="${L}"/>`;
    const edges = {
      3: `<line x1="19" y1="6" x2="41" y2="6" stroke="${P}" stroke-width="6" stroke-linecap="round"/>`,
      4: `<line x1="19" y1="94" x2="41" y2="94" stroke="${P}" stroke-width="6" stroke-linecap="round"/>`,
      5: `<line x1="14" y1="13" x2="14" y2="87" stroke="${P}" stroke-width="6" stroke-linecap="round"/>`,
      6: `<line x1="46" y1="13" x2="46" y2="87" stroke="${P}" stroke-width="6" stroke-linecap="round"/>`,
    };
    mark = screen + edges[slot];
  }
  return `<svg width="${size * 0.6}" height="${size}" viewBox="0 0 60 100" aria-hidden="true">${body}${mark}</svg>`;
}

function renderSlots() {
  const list = el("slot-list");
  list.replaceChildren();
  const photos = state.appraisal.photos;
  let taken = 0;
  Object.keys(photos).forEach((slot) => {
    const p = photos[slot];
    if (p.attempt) taken += 1;
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "face-item";
    btn.dataset.slot = slot;
    const thumb = document.createElement("span");
    thumb.className = "thumb";
    if (state.thumbs[slot]) {
      const img = document.createElement("img");
      img.src = state.thumbs[slot];
      img.alt = "";
      thumb.appendChild(img);
    } else {
      thumb.innerHTML = faceSvg(Number(slot), 40);
    }
    const text = document.createElement("span");
    text.className = "face-text";
    text.textContent = p.name;
    const sub = document.createElement("span");
    sub.className = "item-sub";
    sub.textContent = FACE_SUBS[slot];
    text.appendChild(sub);
    const [label, kind] = qualityPill(p);
    const pill = document.createElement("span");
    pill.className = "status-pill" + (kind ? " " + kind : "");
    pill.textContent = label;
    btn.append(thumb, text, pill);
    btn.addEventListener("click", () => run(async () => openCamera(Number(slot))));
    list.appendChild(btn);
  });
  el("taken-count").textContent = String(taken);
  el("btn-analyze").disabled = taken < Object.keys(photos).length;
  el("skip-box").hidden = taken > 0;
}

function openCamera(slot) {
  clearErrors();
  state.slot = slot;
  state.blob = null;
  const name = state.appraisal.photos[String(slot)].name;
  el("SC-07").dataset.title = name;
  el("SC-08").dataset.title = name + "の確認";
  el("cam-diagram").innerHTML = faceSvg(slot, 120);
  el("cam-guide").textContent = GUIDES[slot];
  el("in-photo").value = "";
  show("SC-07");
}

function resizeImage(file, maxSide = 1600) {
  return new Promise((resolve, reject) => {
    const url = URL.createObjectURL(file);
    const img = new Image();
    const timer = setTimeout(() => {
      URL.revokeObjectURL(url);
      reject(new Error("timeout"));
    }, 20000);
    img.onload = () => {
      clearTimeout(timer);
      const scale = Math.min(1, maxSide / Math.max(img.naturalWidth, img.naturalHeight));
      const canvas = document.createElement("canvas");
      canvas.width = Math.round(img.naturalWidth * scale);
      canvas.height = Math.round(img.naturalHeight * scale);
      canvas.getContext("2d").drawImage(img, 0, 0, canvas.width, canvas.height);
      URL.revokeObjectURL(url);
      canvas.toBlob((b) => (b ? resolve(b) : reject(new Error("toBlob"))), "image/jpeg", 0.88);
    };
    img.onerror = () => {
      clearTimeout(timer);
      URL.revokeObjectURL(url);
      reject(new Error("load"));
    };
    img.src = url;
  });
}

async function onPhotoPicked() {
  const file = el("in-photo").files[0];
  if (!file || state.current !== "SC-07") return;
  el("err-photo").hidden = true;
  try {
    state.blob = await resizeImage(file);
  } catch (e) {
    el("err-photo").textContent = "写真を読み込めませんでした。もう一度撮ってください";
    el("err-photo").hidden = false;
    return;
  }
  if (el("preview").src.startsWith("blob:")) URL.revokeObjectURL(el("preview").src);
  el("preview").src = URL.createObjectURL(state.blob);
  show("SC-08");
}

async function usePhoto() {
  el("upload-status").hidden = false;
  try {
    const res = await api(`/photos?slot=${state.slot}`, { method: "POST", body: state.blob, contentType: "image/jpeg" });
    const p = state.appraisal.photos[String(res.slot)];
    if (state.thumbs[res.slot]) URL.revokeObjectURL(state.thumbs[res.slot]);
    state.thumbs[res.slot] = URL.createObjectURL(state.blob);
    p.attempt = res.attempt;
    p.quality = res.quality;
    state.appraisal.grade = null;
    state.appraisal.amount_yen = null;
    renderSlots();
    show("SC-06");
  } finally {
    el("upload-status").hidden = true;
  }
}

async function analyze() {
  show("SC-09");
  let res;
  try {
    res = await api("/analyze", { method: "POST" });
  } catch (err) {
    show("SC-06");
    throw err;
  }
  if (res.result === "RETAKE") {
    const list = el("retake-list");
    list.replaceChildren();
    res.retake.forEach((r) => {
      const li = document.createElement("li");
      const name = document.createElement("span");
      name.textContent = r.name;
      const pill = document.createElement("span");
      pill.className = "status-pill warn";
      pill.textContent = r.reason;
      li.append(name, pill);
      list.appendChild(li);
    });
    state.appraisal = await api("/appraisal");
    renderSlots();
    show("SC-10");
    return;
  }
  if (res.result === "UNJUDGEABLE") {
    el("unjudgeable-faces").textContent = res.faces.join("・");
    show("SC-11");
    return;
  }
  state.appraisal = res.appraisal;
  renderResult();
  show(state.appraisal.application_no ? "SC-16" : "SC-12");
  if (state.appraisal.application_no) await showApplication();
}

function yen(n) {
  return `${Number(n).toLocaleString("ja-JP")}円`;
}

function renderResult() {
  const a = state.appraisal;
  el("r-model").textContent = a.model_name;
  el("r-storage").textContent = a.capacity_gb >= 1024 ? `${a.capacity_gb / 1024}TB` : `${a.capacity_gb}GB`;
  el("r-color").textContent = a.color;
  el("r-symptoms").textContent = a.symptoms.length ? a.symptoms.join("、") : "なし";
  const faces = Object.keys(a.photos).length;
  el("r-scan").textContent = a.photo_count === 0 ? "なし（撮影せずに申込）" : a.photo_count >= faces ? "あり" : `途中（${a.photo_count} / ${faces}面）`;
  const grades = state.catalog.grades;
  const letter = el("r-grade-letter");
  letter.className = "grade-badge" + (a.grade ? " grade-" + a.grade : "");
  letter.textContent = a.grade || "?";
  el("r-amount-sub").hidden = true;
  if (a.grade) {
    el("r-grade").textContent = grades[a.grade];
    el("r-amount").textContent = a.amount_yen != null ? yen(a.amount_yen) : "目安なし";
  } else {
    letter.textContent = a.photo_count === 0 ? "-" : "?";
    el("r-grade").textContent = a.photo_count === 0 ? "未判定（撮影なし）" : "判定できませんでした";
    el("r-amount").textContent = "目安なし";
    if (a.prices) {
      el("r-amount-sub").textContent = `この機種は ${yen(a.prices.C)}〜${yen(a.prices.A)}`;
      el("r-amount-sub").hidden = false;
    }
  }
  const body = el("r-price-table");
  body.replaceChildren();
  if (a.prices) {
    ["A", "B", "C"].forEach((g) => {
      const tr = document.createElement("tr");
      if (g === a.grade) tr.className = "current";
      [g, grades[g], yen(a.prices[g])].forEach((text) => {
        const td = document.createElement("td");
        td.textContent = text;
        tr.appendChild(td);
      });
      body.appendChild(tr);
    });
  }
  el("r-price-date").textContent = a.price_date;
  el("r-expires").textContent = new Date(a.expires_at).toLocaleString("ja-JP", { dateStyle: "long", timeStyle: "short" }) + " まで";
}

async function showResultWithoutEstimate() {
  state.appraisal = await api("/appraisal");
  renderResult();
  show("SC-12");
}

async function sendApplication() {
  const res = await api("/applications", {
    method: "POST",
    json: { name: el("in-name").value, email: el("in-email").value, imei: el("in-imei").value },
  });
  renderApplication(res);
}

function renderApplication(res) {
  el("done-no").textContent = res.application_no;
  show("SC-16");
}

async function showApplication() {
  renderApplication(await api("/application"));
}

async function resume() {
  state.appraisal = await api("/appraisal");
  prefillInput();
  if (state.appraisal.application_no) {
    await showApplication();
  } else if (state.appraisal.grade) {
    state.mode = state.appraisal.photo_count === 0 ? "info" : "scan";
    renderResult();
    show("SC-12");
  } else {
    renderSlots();
    show("SC-06");
  }
}

function startOver() {
  saveToken(null);
  state.appraisal = null;
  state.inputKey = null;
  state.mode = "scan";
  state.thumbs = {};
  el("in-color").value = "";
  el("in-name").value = "";
  el("in-email").value = "";
  el("in-imei").value = "";
  el("in-other").value = "";
  el("other-box").hidden = true;
  document.querySelectorAll("input[name='symptom']").forEach((c) => {
    c.checked = false;
  });
  fillSeries();
  clearErrors();
  el("resume-box").hidden = true;
  show("SC-03");
}

function wire() {
  const on = (id, fn) => el(id).addEventListener("click", () => run(fn));
  on("btn-start", async () => {
    if (!state.inputKey) state.appraisal = null;
    show("SC-03");
  });
  on("btn-resume", resume);
  on("btn-go-input", async () => {
    state.mode = "scan";
    show("SC-04");
  });
  on("btn-go-info", async () => {
    state.mode = "info";
    show("SC-04");
  });
  on("btn-skip-scan", skipScan);
  on("btn-input-next", async () => {
    if (checkInput()) show("SC-05");
  });
  on("btn-symptom-next", createAppraisal);
  on("btn-analyze", analyze);
  on("btn-retake", async () => openCamera(state.slot));
  on("btn-use-photo", usePhoto);
  on("btn-retake-go", async () => show("SC-06"));
  on("btn-retake-skip", showResultWithoutEstimate);
  on("btn-unj-retake", async () => show("SC-06"));
  on("btn-unj-skip", showResultWithoutEstimate);
  on("btn-apply", async () => show("SC-15"));
  on("btn-apply-send", sendApplication);
  on("btn-start-over", async () => startOver());
  on("btn-new", async () => startOver());
  on("btn-restart-expired", async () => startOver());
  document.querySelectorAll("[data-back]").forEach((b) => b.addEventListener("click", () => run(async () => goBack())));
  window.addEventListener("popstate", onBrowserBack);
  el("in-series").addEventListener("change", fillModels);
  el("in-model").addEventListener("change", fillStorages);
  el("in-photo").addEventListener("change", onPhotoPicked);
}

async function init() {
  wire();
  show("SC-01");
  try {
    state.catalog = await api("/catalog");
  } catch (err) {
    showError(err);
    return;
  }
  fillSeries();
  fillSymptoms();
  if (loadToken()) {
    try {
      state.appraisal = await api("/appraisal");
      el("resume-box").hidden = false;
    } catch (err) {
      saveToken(null);
    }
  }
}

init();
