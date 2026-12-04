/**
 * 中古スマホ検品システム PC側フロントエンド（Android内部検査：PC-03〜PC-09, PC-18）
 * バックエンド FastAPI (`/api/android/*`) とリアルタイムに連携して動作する。
 */

const API = "/api/android";

const state = {
  currentScreen: "PC-03",
  connections: [],
  selectedConnection: null,
  bundle: null, // { inspection, received_device, application, effective_results, reset_jobs, wipe_events, ... }
  webSession: null,
  nfcSession: null,
  pollTimer: null,
};

const STAGE_LABELS = {
  RECEPTION: "受付",
  LOCK_CHECK: "ロック",
  RESET: "初期化",
  INTERNAL: "内部検査",
  FUNCTION_TEST: "動作テスト",
  NFC_FELICA: "NFC",
  APPEARANCE: "外観",
  DECISION: "判定",
};

const STATE_LABELS = {
  NEW: { text: "新しい端末", cls: "badge-info" },
  IN_PROGRESS: { text: "検査中", cls: "badge-info" },
  RESETTING: { text: "初期化中", cls: "badge-warn" },
  RESET_FAILED: { text: "初期化失敗", cls: "badge-ng" },
  ON_HOLD: { text: "保留", cls: "badge-warn" },
  DEFECTIVE: { text: "機能不良", cls: "badge-ng" },
};

const MANUAL_ITEMS = [
  { code: "POWER_BUTTON", label: "電源ボタン" },
  { code: "VOLUME_BUTTON", label: "音量ボタン" },
  { code: "HOME_BUTTON", label: "ホームボタン※" },
  { code: "VIBRATION", label: "バイブレーション" },
  { code: "PROXIMITY_SENSOR", label: "近接センサー" },
  { code: "EARPHONE", label: "イヤホン※" },
  { code: "RECEIVER", label: "レシーバー" },
  { code: "BLUETOOTH", label: "Bluetooth" },
];

const WEB_RESULT_ITEMS = [
  { code: "DISPLAY_UNIFORMITY", label: "画面の色むら" },
  { code: "TOUCHSCREEN", label: "タッチ" },
  { code: "CAMERA_REAR", label: "カメラ（背面）" },
  { code: "CAMERA_FRONT", label: "フロントカメラ" },
  { code: "FLASH", label: "ライト（フラッシュ）" },
  { code: "SPEAKER", label: "スピーカー" },
  { code: "MICROPHONE", label: "マイク" },
  { code: "NFC_TAG", label: "NFCタグ" },
];

// ------------------------------------------------------------------ HTTP helper
async function apiFetch(path, options = {}) {
  const res = await fetch(`${API}${path}`, {
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const msg = data?.detail?.message || data?.detail || `HTTP ${res.status}`;
    throw new Error(msg);
  }
  return data;
}

function showAlert(message, type = "info") {
  const el = document.getElementById("global-alert");
  el.textContent = message;
  el.className = `alert alert-${type}`;
  el.classList.remove("hidden");
}

function clearAlert() {
  document.getElementById("global-alert").classList.add("hidden");
}

function resultBadge(item) {
  if (!item) return `<span class="badge badge-warn">確認待ち</span>`;
  const r = item.result;
  if (r === "PASS") return `<span class="badge badge-ok">OK</span>`;
  if (r === "FAIL") return `<span class="badge badge-ng">NG</span>`;
  if (r === "NA") return `<span class="badge badge-na">対象外</span>`;
  return `<span class="badge badge-warn">未確認</span>`;
}

function escapeHtml(s) {
  return String(s ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

// ------------------------------------------------------------------ 画面遷移
function showScreen(screenId) {
  clearAlert();
  if (state.pollTimer) {
    clearInterval(state.pollTimer);
    state.pollTimer = null;
  }

  state.currentScreen = screenId;
  document.querySelectorAll(".screen").forEach((sec) => sec.classList.add("hidden"));
  const target = document.getElementById(`screen-${screenId}`);
  if (target) target.classList.remove("hidden");
  document.getElementById("screen-badge").textContent = screenId;

  // ステッパー表示更新
  const stepper = document.getElementById("stepper-bar");
  const hasInspection = Boolean(state.bundle?.inspection);
  stepper.querySelectorAll(".step-pill[data-screen]").forEach((btn) => {
    const sc = btn.getAttribute("data-screen");
    btn.classList.remove("active");
    if (sc === screenId || (screenId === "PC-06" && sc === "PC-05") || (screenId === "PC-18" && sc === "PC-05")) {
      btn.classList.add("active");
    }
    if (!hasInspection && sc !== "PC-04") {
      btn.classList.add("disabled");
    } else {
      btn.classList.remove("disabled");
    }
  });

  if (screenId === "PC-03") loadStationDevices(false);
  if (screenId === "PC-04") renderReceptionScreen();
  if (screenId === "PC-05") loadLockCheck();
  if (screenId === "PC-06") renderUnlockRequestScreen();
  if (screenId === "PC-18") renderResetScreen();
  if (screenId === "PC-07") renderInternalScreen();
  if (screenId === "PC-08") initFunctionTestScreen();
  if (screenId === "PC-09") initNfcFelicaScreen();
}

window.showScreen = showScreen;

// ------------------------------------------------------------------ PC-03: 検査台
async function loadStationDevices(scan = true) {
  try {
    const data = await apiFetch(`/station/devices?scan=${scan}`);
    state.connections = data.connections || [];
    document.getElementById("adb-status-label").textContent = data.adb_available
      ? "ADB利用可能（接続監視OK）"
      : "ADB未検出（デモ利用可）";
    renderStationTable();
  } catch (err) {
    showAlert(`端末一覧の取得に失敗しました: ${err.message}`, "ng");
  }
}

function renderStationTable() {
  const tbody = document.getElementById("station-table-body");
  if (!state.connections.length) {
    tbody.innerHTML = `<tr><td colspan="6" class="muted">接続されているAndroid端末がありません。「USB端末を再スキャン」または「デモ端末追加」を押してください。</td></tr>`;
    return;
  }

  tbody.innerHTML = state.connections
    .map((c) => {
      const stageText = c.current_stage ? STAGE_LABELS[c.current_stage] || c.current_stage : "―";
      const st = STATE_LABELS[c.state] || { text: c.state, cls: "badge-info" };
      const actionBtn = c.inspection_id
        ? `<button class="btn btn-sm btn-primary" onclick="resumeInspection(${c.inspection_id}, '${c.current_stage || "LOCK_CHECK"}')">続きから</button>`
        : `<button class="btn btn-sm btn-primary" onclick="startReception(${c.id})">受付する</button>`;
      return `
        <tr>
          <td><strong>${c.slot_no}</strong></td>
          <td>${escapeHtml(c.model_name || "Android端末")} ${c.capacity_gb ? `<span class="muted">(${c.capacity_gb}GB)</span>` : ""}</td>
          <td><code>${escapeHtml(c.imei || c.serial_number || "-")}</code></td>
          <td>${escapeHtml(stageText)}</td>
          <td><span class="badge ${st.cls}">${escapeHtml(st.text)}</span></td>
          <td>
            <div class="btn-row">
              ${actionBtn}
              <button class="btn btn-sm" onclick="removeConnection(${c.id})">切断</button>
            </div>
          </td>
        </tr>
      `;
    })
    .join("");
}

window.startReception = function (connectionId) {
  state.selectedConnection = state.connections.find((c) => c.id === connectionId) || null;
  state.bundle = null;
  state.webSession = null;
  state.nfcSession = null;
  showScreen("PC-04");
};

window.resumeInspection = async function (inspectionId, currentStage) {
  try {
    state.bundle = await apiFetch(`/inspections/${inspectionId}`);
    state.webSession = null;
    state.nfcSession = null;
    const stageToScreen = {
      RECEPTION: "PC-05",
      LOCK_CHECK: "PC-05",
      RESET: "PC-18",
      INTERNAL: "PC-07",
      FUNCTION_TEST: "PC-08",
      NFC_FELICA: "PC-09",
    };
    showScreen(stageToScreen[currentStage] || "PC-07");
  } catch (err) {
    showAlert(`検査情報の読込に失敗しました: ${err.message}`, "ng");
  }
};

window.removeConnection = async function (connectionId) {
  try {
    await apiFetch(`/station/devices/${connectionId}`, { method: "DELETE" });
    await loadStationDevices(false);
  } catch (err) {
    showAlert(err.message, "ng");
  }
};

// ------------------------------------------------------------------ PC-04: 受付
function renderReceptionScreen() {
  const c = state.selectedConnection;
  if (!c) {
    showScreen("PC-03");
    return;
  }
  document.getElementById("rec-model").textContent = c.model_name || "-";
  document.getElementById("rec-capacity").textContent = c.capacity_gb ? `${c.capacity_gb}GB` : "-";
  document.getElementById("rec-imei").textContent = c.imei || "（取得不可／未設定）";
  document.getElementById("rec-serial").textContent = c.serial_number || "-";
  searchApplications({ applicationNo: "", imei: "" });
}

async function searchApplications({ applicationNo = "", imei = "" } = {}) {
  try {
    const qs = new URLSearchParams();
    if (applicationNo) qs.set("application_no", applicationNo);
    if (imei) qs.set("imei", imei);
    const data = await apiFetch(`/applications/search?${qs.toString()}`);
    const tbody = document.getElementById("app-search-body");
    const rows = data.applications || [];
    if (!rows.length) {
      tbody.innerHTML = `<tr><td colspan="7" class="muted">該当する申込が見つかりませんでした。</td></tr>`;
      return;
    }
    tbody.innerHTML = rows
      .map((a) => {
        const disabled = a.already_received ? "disabled" : "";
        const label = a.already_received ? "受付済" : "この申込で受付する";
        return `
          <tr>
            <td><strong>${escapeHtml(a.application_no)}</strong></td>
            <td>${escapeHtml(a.applicant_name)}</td>
            <td>${escapeHtml(a.model_name)} ${a.capacity_gb}GB</td>
            <td>${escapeHtml(a.grade || "-")}</td>
            <td>${a.amount_yen != null ? `${Number(a.amount_yen).toLocaleString()}円` : "-"}</td>
            <td>${escapeHtml((a.submitted_at || "").slice(0, 10))}</td>
            <td>
              <button class="btn btn-sm btn-primary" ${disabled} onclick="confirmReception(${a.id})">${label}</button>
            </td>
          </tr>
        `;
      })
      .join("");
  } catch (err) {
    showAlert(`申込検索に失敗しました: ${err.message}`, "ng");
  }
}

window.confirmReception = async function (applicationId) {
  if (!state.selectedConnection) return;
  try {
    state.bundle = await apiFetch("/receptions", {
      method: "POST",
      body: JSON.stringify({
        connection_id: state.selectedConnection.id,
        application_id: applicationId,
        staff_id: 1,
      }),
    });
    showScreen("PC-05");
  } catch (err) {
    showAlert(`受付登録に失敗しました: ${err.message}`, "ng");
  }
};

// ------------------------------------------------------------------ PC-05: ロック確認
async function loadLockCheck() {
  if (!state.bundle?.inspection) return;
  const tbody = document.getElementById("lock-table-body");
  tbody.innerHTML = `<tr><td colspan="3" class="muted">ADBでロック状態を読み取り中...</td></tr>`;
  try {
    const data = await apiFetch(`/inspections/${state.bundle.inspection.id}/lock-check`, { method: "POST" });
    state.bundle = data.bundle;
    const rows = data.lock_status.rows || [];
    tbody.innerHTML = rows
      .map((r) => {
        const cls = r.severity === "danger" ? "badge-ng" : r.severity === "warn" ? "badge-warn" : "badge-ok";
        return `
          <tr>
            <td><strong>${escapeHtml(r.item)}</strong></td>
            <td><span class="badge ${cls}">${escapeHtml(r.status)}</span></td>
            <td>${escapeHtml(r.meaning)}</td>
          </tr>
        `;
      })
      .join("");
  } catch (err) {
    showAlert(`ロック状態の取得に失敗しました: ${err.message}`, "ng");
  }
}

async function chooseLockRoute(route) {
  if (!state.bundle?.inspection) return;
  try {
    state.bundle = await apiFetch(`/inspections/${state.bundle.inspection.id}/lock-route`, {
      method: "POST",
      body: JSON.stringify({ lock_route: route, staff_id: 1 }),
    });
    if (route === "RESET_AND_INSPECT") {
      showScreen("PC-18");
    } else if (route === "UNLOCK_REQUEST") {
      showScreen("PC-06");
    } else {
      showAlert("機能不良として登録しました。", "warn");
      setTimeout(() => showScreen("PC-03"), 1000);
    }
  } catch (err) {
    showAlert(err.message, "ng");
  }
}

// ------------------------------------------------------------------ PC-06: 解除依頼と保留
function renderUnlockRequestScreen() {
  if (!state.bundle?.inspection) return;
  const insp = state.bundle.inspection;
  const app = state.bundle.application;
  document.getElementById("ul-device").textContent = `${insp.model_name || "-"} (IMEI: ${insp.imei || "-"})`;
  document.getElementById("ul-app-no").textContent = app ? app.application_no : "申込なし";
  document.getElementById("ul-applicant").textContent = app ? app.applicant_name : "未登録";
  document.getElementById("ul-contact").textContent = app ? app.applicant_email : "申込登録後に送信可能";

  const warn = document.getElementById("ul-no-app-warn");
  if (!app) {
    warn.classList.remove("hidden");
  } else {
    warn.classList.add("hidden");
  }
}

async function submitUnlockRequest(status) {
  if (!state.bundle?.inspection) return;
  const requestText = document.getElementById("ul-request-text").value.trim();
  const note = document.getElementById("ul-note").value.trim() || null;
  const channel = document.getElementById("ul-channel").value || null;
  try {
    const data = await apiFetch(`/inspections/${state.bundle.inspection.id}/unlock-requests`, {
      method: "POST",
      body: JSON.stringify({
        request_text: requestText,
        note,
        status,
        channel,
        staff_id: 1,
      }),
    });
    state.bundle = data.bundle;
    showAlert(
      status === "DRAFT" ? "解除依頼を保留（下書き）として保存しました。" : "解除依頼を送信済みとして記録しました。",
      "ok"
    );
  } catch (err) {
    showAlert(`解除依頼の記録エラー: ${err.message}`, "ng");
  }
}

// ------------------------------------------------------------------ PC-18: 初期化
function renderResetScreen() {
  if (!state.bundle) return;
  const jobs = state.bundle.reset_jobs || [];
  const latest = jobs[0];
  const heading = document.getElementById("reset-heading");
  const msg = document.getElementById("reset-message");
  const startActs = document.getElementById("reset-actions");
  const doneActs = document.getElementById("reset-done-actions");
  const failActs = document.getElementById("reset-fail-actions");

  startActs.classList.remove("hidden");
  doneActs.classList.add("hidden");
  failActs.classList.add("hidden");

  if (latest?.status === "SUCCEEDED") {
    heading.textContent = "初期化が完了しました";
    msg.textContent = "端末本体の消去記録（E013）と初期化ジョブ（E020）を保存しました。内部検査へ進んでください。";
    doneActs.classList.remove("hidden");
  } else if (latest?.status === "FAILED") {
    heading.textContent = "初期化を完了できませんでした";
    msg.textContent = `エラーコード: ${latest.error_code || "UNKNOWN"}。接続を確認して再試行するか、ロック確認に戻ってください。`;
    failActs.classList.remove("hidden");
  } else {
    heading.textContent = "初期化を実行します";
    msg.textContent = "端末をUSBで接続したまま下のボタンを押してください。";
  }

  const tbody = document.getElementById("reset-history-body");
  if (!jobs.length) {
    tbody.innerHTML = `<tr><td colspan="6" class="muted">まだ初期化ジョブの履歴はありません。</td></tr>`;
  } else {
    tbody.innerHTML = jobs
      .map(
        (j) => `
        <tr>
          <td>#${j.attempt_no}</td>
          <td><span class="badge ${j.status === "SUCCEEDED" ? "badge-ok" : "badge-ng"}">${escapeHtml(j.status)}</span></td>
          <td>${escapeHtml(j.started_at || "-")}</td>
          <td>${escapeHtml(j.finished_at || "-")}</td>
          <td>${j.wipe_event_id ?? "-"}</td>
          <td>${escapeHtml(j.error_code || "-")}</td>
        </tr>
      `
      )
      .join("");
  }
}

async function runReset({ executeRealReset = false, simulateFailure = false } = {}) {
  if (!state.bundle?.inspection) return;
  if (executeRealReset && !confirm("本当に接続中のAndroid実機を初期化（データ消去）しますか？")) {
    return;
  }
  document.getElementById("reset-heading").textContent = "初期化しています。端末を接続したままお待ちください...";
  try {
    const data = await apiFetch(`/inspections/${state.bundle.inspection.id}/reset`, {
      method: "POST",
      body: JSON.stringify({
        execute_real_reset: executeRealReset,
        simulate_failure: simulateFailure,
        staff_id: 1,
      }),
    });
    state.bundle = data.bundle;
    renderResetScreen();
  } catch (err) {
    showAlert(`初期化実行エラー: ${err.message}`, "ng");
  }
}

// ------------------------------------------------------------------ PC-07: 内部検査
function renderInternalScreen() {
  if (!state.bundle?.inspection) return;
  const insp = state.bundle.inspection;
  const eff = state.bundle.effective_results || {};
  const deviceWiped = (state.bundle.wipe_events || []).some((w) => w.target === "DEVICE" && w.result === "SUCCESS");

  document.getElementById("int-model").textContent = insp.model_name || "-";
  document.getElementById("int-capacity").textContent = insp.capacity_gb ? `${insp.capacity_gb}GB` : "-";
  document.getElementById("int-imei").textContent = insp.imei || "-";
  document.getElementById("int-serial").textContent = insp.serial_number || "-";
  document.getElementById("int-os").textContent = insp.os_version || "-";
  document.getElementById("int-battery").textContent =
    insp.battery_pct != null ? `最大容量 ${insp.battery_pct}%` : "未取得（機種制限または未スキャン）";
  document.getElementById("int-cycle").textContent = insp.cycle_count != null ? `${insp.cycle_count}回` : "未取得";

  const secItems = [
    { label: "MDM", item: eff.MDM },
    { label: "改造（root化）", item: eff.JAILBREAK_ROOT },
    { label: "SIMロック", item: eff.SIM_LOCK },
    { label: "アクティベーションロック", item: eff.ACTIVATION_LOCK },
    { label: "技術適格", item: eff.TECH_COMPLIANCE },
  ];
  document.getElementById("int-security-body").innerHTML =
    secItems
      .map(
        (s) => `
      <tr>
        <th>${escapeHtml(s.label)}</th>
        <td>${resultBadge(s.item)} <span class="muted">${escapeHtml(s.item?.value_text || "")}</span></td>
      </tr>
    `
      )
      .join("") +
    `<tr><th>初期化</th><td>${
      deviceWiped ? `<span class="badge badge-ok">初期化済み</span>` : `<span class="badge badge-warn">未確認</span>`
    }</td></tr>`;

  const autoItems = [
    { label: "充電端子", item: eff.CONNECTOR },
    { label: "Wi-Fi", item: eff.WIFI },
    { label: "SIM認識", item: eff.SIM_RECOGNITION },
    { label: "4G/LTE", item: eff.CELLULAR_4G_LTE },
    { label: "Bluetooth", item: eff.BLUETOOTH },
    { label: "スピーカー", item: eff.SPEAKER },
    { label: "マイク", item: eff.MICROPHONE },
  ];
  document.getElementById("int-autotest-body").innerHTML = autoItems
    .map(
      (a) => `
      <tr>
        <th>${escapeHtml(a.label)}</th>
        <td>${resultBadge(a.item)} <div class="muted">${escapeHtml(a.item?.value_text || "")}</div></td>
      </tr>
    `
    )
    .join("");
}

async function runInternalScan() {
  if (!state.bundle?.inspection) return;
  showAlert("ADBおよびAndroid検査アプリで端末情報・自動テストを取得しています...", "info");
  try {
    const data = await apiFetch(`/inspections/${state.bundle.inspection.id}/internal-scan`, {
      method: "POST",
      body: JSON.stringify({ run_companion_app: true, staff_id: 1 }),
    });
    state.bundle = data.bundle;
    renderInternalScreen();
    showAlert("内部検査（ADB＋自動テスト）の取得が完了し、DBへ保存しました。", "ok");
  } catch (err) {
    showAlert(`内部検査の取得に失敗しました: ${err.message}`, "ng");
  }
}

// ------------------------------------------------------------------ PC-08: 動作テスト
async function initFunctionTestScreen() {
  if (!state.bundle?.inspection) return;
  renderManualItemsTable();
  renderWebResultsTable();
  if (!state.webSession || state.webSession.session.inspection_id !== state.bundle.inspection.id) {
    await issueWebSession("DEVICE_TEST");
  } else {
    renderQrBox(state.webSession);
  }
  state.pollTimer = setInterval(refreshInspectionBundle, 4000);
}

async function issueWebSession(purpose) {
  if (!state.bundle?.inspection) return;
  try {
    const data = await apiFetch(`/inspections/${state.bundle.inspection.id}/web-sessions`, {
      method: "POST",
      body: JSON.stringify({ purpose, ttl_minutes: 30, staff_id: 1 }),
    });
    if (purpose === "DEVICE_TEST") {
      state.webSession = data;
      renderQrBox(data);
    } else {
      state.nfcSession = data;
      renderNfcBox(data);
    }
  } catch (err) {
    showAlert(`セッション発行に失敗しました: ${err.message}`, "ng");
  }
}

function renderQrBox(sessionData) {
  const qrEl = document.getElementById("qr-container");
  const url = sessionData.url;
  const img = document.createElement("img");
  img.alt = "Web検査QRコード";
  img.width = 176;
  img.height = 176;
  img.src = `https://api.qrserver.com/v1/create-qr-code/?size=180x180&data=${encodeURIComponent(url)}`;
  img.onerror = () => {
    qrEl.innerHTML = `<div class="muted" style="padding: 16px;">（オフライン環境のためQR画像省略：下のURLまたは別タブボタンから開いてください）</div>`;
  };
  qrEl.innerHTML = "";
  qrEl.appendChild(img);
  document.getElementById("web-test-url").textContent = url;
  document.getElementById("link-open-web-test").href = sessionData.local_url;
}

function renderWebResultsTable() {
  const eff = state.bundle?.effective_results || {};
  document.getElementById("web-results-body").innerHTML = WEB_RESULT_ITEMS.map((item) => {
    const r = eff[item.code];
    return `
      <tr>
        <td><strong>${escapeHtml(item.label)}</strong></td>
        <td>${resultBadge(r)}</td>
        <td class="muted">${escapeHtml(r?.value_text || (r ? r.source : "未送信"))}</td>
      </tr>
    `;
  }).join("");
}

function renderManualItemsTable() {
  const eff = state.bundle?.effective_results || {};
  document.getElementById("manual-items-body").innerHTML = MANUAL_ITEMS.map((item) => {
    const cur = eff[item.code]?.result || "";
    const radio = (val, label) => `
      <label>
        <input type="radio" name="manual_${item.code}" value="${val}" ${cur === val ? "checked" : ""} />
        ${label}
      </label>
    `;
    return `
      <tr>
        <td><strong>${escapeHtml(item.label)}</strong></td>
        <td>
          <div class="radio-group">
            ${radio("PASS", "OK")}
            ${radio("FAIL", "NG")}
            ${radio("NA", "対象外")}
          </div>
        </td>
      </tr>
    `;
  }).join("");
}

async function saveManualResultsAndNext() {
  if (!state.bundle?.inspection) return;
  const items = [];
  for (const m of MANUAL_ITEMS) {
    const checked = document.querySelector(`input[name="manual_${m.code}"]:checked`);
    if (checked) {
      items.push({ item_code: m.code, result: checked.value, value_text: `手動確認: ${checked.value}` });
    }
  }
  try {
    const data = await apiFetch(`/inspections/${state.bundle.inspection.id}/manual-results`, {
      method: "POST",
      body: JSON.stringify({ items, staff_id: 1, advance_to_nfc: true }),
    });
    state.bundle = data.bundle;
    showScreen("PC-09");
  } catch (err) {
    showAlert(`手動項目の保存に失敗しました: ${err.message}`, "ng");
  }
}

// ------------------------------------------------------------------ PC-09: NFC・FeliCa
async function initNfcFelicaScreen() {
  if (!state.bundle?.inspection) return;
  renderNfcFelicaStatus();
  if (!state.nfcSession || state.nfcSession.session.inspection_id !== state.bundle.inspection.id) {
    await issueWebSession("NFC");
  } else {
    renderNfcBox(state.nfcSession);
  }
  state.pollTimer = setInterval(refreshInspectionBundle, 4000);
}

function renderNfcBox(sessionData) {
  document.getElementById("nfc-url-box").textContent = sessionData.url;
  document.getElementById("link-open-nfc-test").href = sessionData.local_url;
}

function renderNfcFelicaStatus() {
  const eff = state.bundle?.effective_results || {};
  const felica = eff.FELICA;
  const nfc = eff.NFC_TAG;

  document.getElementById("felica-idm").textContent = felica?.value_text || "---- ---- ---- ----";
  document.getElementById("felica-result-badge").outerHTML = `<span id="felica-result-badge">${resultBadge(felica)}</span>`;
  document.getElementById("felica-note").textContent = felica?.note || "";

  document.getElementById("nfc-result-badge").outerHTML = `<span id="nfc-result-badge">${resultBadge(nfc)}</span>`;

  const felicaWiped = (state.bundle?.wipe_events || []).find((w) => w.target === "FELICA" && w.result === "SUCCESS");
  document.getElementById("felica-wipe-status").innerHTML = felicaWiped
    ? `<span class="badge badge-ok">消去済み (${escapeHtml(felicaWiped.performed_at)})</span>`
    : `<span class="muted">未記録</span>`;
}

async function readFelica(demo = false) {
  if (!state.bundle?.inspection) return;
  showAlert("FeliCaリーダー（PaSoRi）へ端末をかざしてください...", "info");
  try {
    const data = await apiFetch(`/inspections/${state.bundle.inspection.id}/felica-read`, {
      method: "POST",
      body: JSON.stringify({ demo, timeout_seconds: 10, staff_id: 1 }),
    });
    state.bundle = data.bundle;
    renderNfcFelicaStatus();
    showAlert(data.felica.message, data.felica.ok ? "ok" : "ng");
  } catch (err) {
    showAlert(`FeliCa読み取りエラー: ${err.message}`, "ng");
  }
}

async function markFelicaWipeDone() {
  if (!state.bundle?.inspection) return;
  try {
    const data = await apiFetch(`/inspections/${state.bundle.inspection.id}/felica-wipe`, {
      method: "POST",
      body: JSON.stringify({ result: "SUCCESS", note: "おサイフケータイご利用状況確認・データ消去済み", staff_id: 1 }),
    });
    state.bundle = data.bundle;
    renderNfcFelicaStatus();
    showAlert("FeliCaデータ消去済み（E013 wipe_events）を記録しました。", "ok");
  } catch (err) {
    showAlert(err.message, "ng");
  }
}

async function disableUsbDebug() {
  if (!state.bundle?.inspection) return;
  try {
    const data = await apiFetch(`/inspections/${state.bundle.inspection.id}/disable-usb-debug`, { method: "POST" });
    showAlert(data.message, data.ok ? "ok" : "warn");
  } catch (err) {
    showAlert(err.message, "ng");
  }
}

async function refreshInspectionBundle() {
  if (!state.bundle?.inspection) return;
  try {
    state.bundle = await apiFetch(`/inspections/${state.bundle.inspection.id}`);
    if (state.currentScreen === "PC-08") renderWebResultsTable();
    if (state.currentScreen === "PC-09") renderNfcFelicaStatus();
  } catch (_) {
    // ポーリング失敗時は静かに無視
  }
}

// ------------------------------------------------------------------ イベント配線
document.addEventListener("DOMContentLoaded", () => {
  document.getElementById("nav-station").addEventListener("click", () => showScreen("PC-03"));
  document.querySelectorAll(".step-pill[data-screen]").forEach((btn) => {
    btn.addEventListener("click", () => {
      if (btn.classList.contains("disabled")) return;
      showScreen(btn.getAttribute("data-screen"));
    });
  });

  // PC-03
  document.getElementById("btn-scan-usb").addEventListener("click", () => loadStationDevices(true));
  document.getElementById("btn-add-demo-ok").addEventListener("click", async () => {
    await apiFetch("/station/demo-device", {
      method: "POST",
      body: JSON.stringify({
        model_name: "Google Pixel 8",
        capacity_gb: 128,
        imei: "351234567890123",
        has_google_lock: false,
        has_passcode: true,
        has_felica: true,
        battery_pct: 92,
        cycle_count: 185,
      }),
    });
    await loadStationDevices(false);
  });
  document.getElementById("btn-add-demo-lock").addEventListener("click", async () => {
    await apiFetch("/station/demo-device", {
      method: "POST",
      body: JSON.stringify({
        model_name: "Galaxy S23",
        capacity_gb: 256,
        imei: "359876543210987",
        has_google_lock: true,
        has_passcode: true,
        has_felica: true,
        battery_pct: 86,
        cycle_count: 310,
      }),
    });
    await loadStationDevices(false);
  });

  // PC-04
  document.getElementById("btn-search-app-no").addEventListener("click", () => {
    searchApplications({ applicationNo: document.getElementById("input-app-no").value.trim() });
  });
  document.getElementById("btn-search-by-imei").addEventListener("click", () => {
    const imei = state.selectedConnection?.imei || "";
    searchApplications({ imei });
  });
  document.getElementById("btn-search-all-apps").addEventListener("click", () => searchApplications({}));
  document.getElementById("btn-receive-without-app").addEventListener("click", () => confirmReception(null));

  // PC-05
  document.getElementById("btn-recheck-lock").addEventListener("click", loadLockCheck);
  document.getElementById("btn-route-reset").addEventListener("click", () => chooseLockRoute("RESET_AND_INSPECT"));
  document.getElementById("btn-route-unlock").addEventListener("click", () => chooseLockRoute("UNLOCK_REQUEST"));
  document.getElementById("btn-route-defective").addEventListener("click", () => chooseLockRoute("DEFECTIVE"));

  // PC-06
  document.getElementById("btn-ul-save-draft").addEventListener("click", () => submitUnlockRequest("DRAFT"));
  document.getElementById("btn-ul-mark-sent").addEventListener("click", () => submitUnlockRequest("SENT"));

  // PC-18
  document.getElementById("btn-run-reset-safe").addEventListener("click", () => runReset({ executeRealReset: false }));
  document.getElementById("btn-run-reset-real").addEventListener("click", () => runReset({ executeRealReset: true }));
  document.getElementById("btn-run-reset-fail-sim").addEventListener("click", () => runReset({ simulateFailure: true }));
  document.getElementById("btn-retry-reset").addEventListener("click", () => runReset({ executeRealReset: false }));
  document.getElementById("btn-goto-internal").addEventListener("click", () => {
    showScreen("PC-07");
    runInternalScan();
  });

  // PC-07
  document.getElementById("btn-run-internal-scan").addEventListener("click", runInternalScan);
  document.getElementById("btn-goto-function-test").addEventListener("click", () => showScreen("PC-08"));

  // PC-08
  document.getElementById("btn-issue-web-session").addEventListener("click", () => issueWebSession("DEVICE_TEST"));
  document.getElementById("btn-refresh-web-results").addEventListener("click", refreshInspectionBundle);
  document.getElementById("btn-save-manual-next").addEventListener("click", saveManualResultsAndNext);

  // PC-09
  document.getElementById("btn-read-felica-real").addEventListener("click", () => readFelica(false));
  document.getElementById("btn-read-felica-demo").addEventListener("click", () => readFelica(true));
  document.getElementById("btn-issue-nfc-session").addEventListener("click", () => issueWebSession("NFC"));
  document.getElementById("btn-refresh-nfc").addEventListener("click", refreshInspectionBundle);
  document.getElementById("btn-felica-wipe-done").addEventListener("click", markFelicaWipeDone);
  document.getElementById("btn-disable-usb-debug").addEventListener("click", disableUsbDebug);
  document.getElementById("btn-finish-android-flow").addEventListener("click", () => {
    showAlert("Android内部検査・動作テスト・NFC/FeliCa工程が完了しました！外観検査（PC-10）へ引き継ぎ可能です。", "ok");
  });

  loadStationDevices(true);
});
