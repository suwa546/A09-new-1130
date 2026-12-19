/**
 * 中古スマホ検品システム PC側フロントエンド（Android内部検査：PC-03〜PC-09, PC-18）
 * バックエンド FastAPI (`/api/android/*`) とリアルタイムに連携して動作する。
 */

const API = "/api/android";
const VISION_API = "/api/vision";

const state = {
  currentScreen: "PC-01",
  demo: false,
  staffId: 1,
  connections: [],
  selectedConnection: null,
  bundle: null, // { inspection, received_device, application, effective_results, reset_jobs, wipe_events, ... }
  webSession: null,
  nfcSession: null,
  pollTimer: null,
  appearance: null,
  selectedSlotNo: 2, // 資料PC-10見本通り既定は「前面（横からの光）」
  showDefectBoxes: true,
  showEnhancedImage: false,
  decision: null,
  registeredInventory: null,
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
  COMPLETED: { text: "登録完了", cls: "badge-ok" },
};

const MANUAL_ITEMS_ANDROID = [
  { code: "POWER_BUTTON", label: "電源ボタン" },
  { code: "VOLUME_BUTTON", label: "音量ボタン" },
  { code: "HOME_BUTTON", label: "ホームボタン※" },
  { code: "VIBRATION", label: "バイブレーション" },
  { code: "PROXIMITY_SENSOR", label: "近接センサー" },
  { code: "EARPHONE", label: "イヤホン※" },
  { code: "RECEIVER", label: "レシーバー" },
  { code: "BLUETOOTH", label: "Bluetooth" },
];

const MANUAL_ITEMS_IOS = [
  { code: "POWER_BUTTON", label: "電源ボタン" },
  { code: "VOLUME_BUTTON", label: "音量ボタン" },
  { code: "SILENT_SWITCH", label: "サイレントスイッチ" },
  { code: "HOME_BUTTON", label: "ホームボタン※" },
  { code: "VIBRATION", label: "バイブレーション" },
  { code: "PROXIMITY_SENSOR", label: "近接センサー" },
  { code: "EARPHONE", label: "イヤホン※" },
  { code: "RECEIVER", label: "レシーバー" },
  { code: "CELLULAR_4G_LTE", label: "4G/LTE" },
  { code: "BLUETOOTH", label: "Bluetooth" },
  { code: "ACTIVATION_LOCK", label: "アクティベーションロック（「探す」オフ）" },
];

function currentOsType() {
  return state.bundle?.os_type || state.selectedConnection?.os_type || "android";
}

function getManualItems() {
  return currentOsType() === "ios" ? MANUAL_ITEMS_IOS : MANUAL_ITEMS_ANDROID;
}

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
  const res = await fetch(`${state.demo ? "/demo" : ""}${API}${path}`, {
    credentials: state.demo ? "omit" : "same-origin",
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const msg = data?.detail?.message || data?.detail || `HTTP ${res.status}`;
    throw Object.assign(new Error(msg), { status: res.status, field: data?.detail?.field });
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
function showScreen(screenId, scan = false) {
  clearAlert();
  if (state.pollTimer) {
    clearInterval(state.pollTimer);
    state.pollTimer = null;
  }

  state.currentScreen = screenId;
  document.querySelectorAll(".screen").forEach((sec) => sec.classList.add("hidden"));
  const userFormScreen = screenId === "PC-19" || screenId === "PC-20";
  const target = document.getElementById(userFormScreen ? "screen-user-form" : `screen-${screenId}`);
  if (target) target.classList.remove("hidden");
  document.getElementById("screen-badge").textContent = screenId;

  // ステッパー表示更新
  const stepper = document.getElementById("stepper-bar");
  const navId = {
    "PC-02": "nav-home", "PC-13": "nav-inventory", "PC-15": "nav-work-time",
    "PC-16": "nav-users", "PC-19": "nav-users", "PC-20": "nav-users",
  }[screenId] || "nav-station";
  stepper.classList.toggle("hidden", navId !== "nav-station");
  document.getElementById("adb-status-label").classList.toggle("hidden", navId !== "nav-station");
  for (const button of document.querySelectorAll(".nav-button")) {
    const active = button.id === navId;
    button.classList.toggle("active", active);
    if (active) button.setAttribute("aria-current", "page");
    else button.removeAttribute("aria-current");
  }
  document.title = document.getElementById(navId).textContent + " | 中古スマホ検品システム";
  const hasInspection = Boolean(state.bundle?.inspection);
  stepper.querySelectorAll(".step-pill[data-screen]").forEach((btn) => {
    const sc = btn.getAttribute("data-screen");
    btn.classList.remove("active");
    if (
      sc === screenId ||
      (screenId === "PC-06" && sc === "PC-05") ||
      (screenId === "PC-18" && sc === "PC-05") ||
      (screenId === "PC-21" && sc === "PC-10") ||
      (screenId === "PC-12" && sc === "PC-11")
    ) {
      btn.classList.add("active");
    }
    if (!hasInspection && sc !== "PC-04") {
      btn.classList.add("disabled");
    } else {
      btn.classList.remove("disabled");
    }
  });

  if (screenId === "PC-02") loadHome();
  if (screenId === "PC-13") loadInventory();
  if (screenId === "PC-15") loadWorkTime();
  if (screenId === "PC-16") loadUsers();
  if (!userFormScreen) document.getElementById("user-form").reset();
  if (screenId === "PC-03") loadStationDevices(scan);
  if (screenId === "PC-04") renderReceptionScreen();
  if (screenId === "PC-05") loadLockCheck();
  if (screenId === "PC-06") renderUnlockRequestScreen();
  if (screenId === "PC-18") renderResetScreen();
  if (screenId === "PC-07") renderInternalScreen();
  if (screenId === "PC-08") initFunctionTestScreen();
  if (screenId === "PC-09") initNfcFelicaScreen();
  if (screenId === "PC-10") loadAppearanceScreen();
  if (screenId === "PC-21") renderPc21Screen();
  if (screenId === "PC-11") loadDecisionScreen();
  if (screenId === "PC-12") renderCompletionScreen();
}

window.showScreen = showScreen;

// PC-02: ホーム
const homeDate = new Intl.DateTimeFormat("ja-JP", {
  year: "numeric", month: "2-digit", day: "2-digit", timeZone: "Asia/Tokyo",
});
let homeRequest;

function downloadCsv(filename, rows) {
  function field(value) {
    let text = String(value ?? "");
    // 表計算ソフトで入力値が数式として実行されるのを防ぐ。
    if (/^\s*[=+@-]/.test(text)) text = "'" + text;
    return '"' + text.replaceAll('"', '""') + '"';
  }
  const csv = rows.map(row => row.map(field).join(",")).join("\r\n");
  const blob = new Blob(["\uFEFF", csv, "\r\n"], { type: "text/csv;charset=utf-8" });
  const link = document.createElement("a");
  link.href = URL.createObjectURL(blob);
  link.download = filename + ".csv";
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
}

async function loadHome() {
  homeRequest?.abort();
  const request = new AbortController();
  homeRequest = request;
  const body = document.getElementById("home-devices");
  const counters = document.querySelectorAll("[data-count]");
  for (const el of counters) el.textContent = "—";
  body.innerHTML = '<tr><td class="home-empty" colspan="5">読み込み中…</td></tr>';
  try {
    const { counts, recent } = await apiFetch("/home", { signal: request.signal });
    if (request.signal.aborted || state.currentScreen !== "PC-02") return;
    for (const el of counters) {
      el.textContent = counts[el.dataset.count].toLocaleString("ja-JP");
      const unit = document.createElement("small");
      unit.textContent = "台";
      el.append(unit);
    }
    if (!recent.length) {
      body.firstElementChild.cells[0].textContent = "登録した端末はまだありません。";
      return;
    }
    body.replaceChildren();
    for (const device of recent) {
      const row = body.insertRow();
      const values = [device.inventory_code, device.model_name, device.sale_grade,
        device.status, homeDate.format(new Date(device.registered_at))];
      for (const value of values) row.insertCell().textContent = value ?? "—";
    }
  } catch (err) {
    if (request.signal.aborted || state.currentScreen !== "PC-02") return;
    body.innerHTML = '<tr><td class="home-empty" colspan="5">データを取得できませんでした。 <button class="btn btn-sm">再読み込み</button></td></tr>';
    body.querySelector("button").addEventListener("click", loadHome);
  }
}

// ------------------------------------------------------------------ PC-03: 検査台
async function loadStationDevices(scan = true) {
  try {
    const data = await apiFetch(`/station/devices?scan=${scan}`);
    state.connections = data.connections || [];
    const adbTxt = data.adb_available ? "ADB:OK" : "ADB:未検出";
    const iosTxt = data.ios_available ? "iOS:OK" : "iOS:未検出";
    const dbTxt = data.db_backend === "mariadb" ? "DB:MariaDB" : "DB:SQLite";
    document.getElementById("adb-status-label").textContent = state.demo ? "模擬端末のみ" : `${adbTxt} / ${iosTxt} / ${dbTxt}`;
    renderStationTable();
  } catch (err) {
    showAlert(`端末一覧の取得に失敗しました: ${err.message}`, "ng");
  }
}

function renderStationTable() {
  const tbody = document.getElementById("station-table-body");
  if (!state.connections.length) {
    const message = state.demo ? "「デモ端末追加」を押して検査を始めてください。"
      : "接続されているAndroid端末がありません。「USB端末を再スキャン」または「デモ端末追加」を押してください。";
    tbody.innerHTML = `<tr><td colspan="6" class="muted">${message}</td></tr>`;
    return;
  }

  tbody.innerHTML = state.connections
    .map((c) => {
      const stageText = c.current_stage ? STAGE_LABELS[c.current_stage] || c.current_stage : "―";
      const st = STATE_LABELS[c.state] || { text: c.state, cls: "badge-info" };
      const actionBtn = c.inspection_id
        ? `<button class="btn btn-sm btn-primary" onclick="resumeInspection(${c.inspection_id}, '${c.current_stage || "LOCK_CHECK"}')">続きから</button>`
        : `<button class="btn btn-sm btn-primary" onclick="startReception(${c.id})">受付する</button>`;
      const osBadge =
        c.os_type === "ios"
          ? `<span class="badge badge-na" style="margin-right:6px;">iPhone</span>`
          : `<span class="badge badge-info" style="margin-right:6px;">Android</span>`;
      return `
        <tr>
          <td><strong>${c.slot_no}</strong></td>
          <td>${osBadge}${escapeHtml(c.model_name || "端末")} ${c.capacity_gb ? `<span class="muted">(${c.capacity_gb}GB)</span>` : ""}</td>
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
      APPEARANCE: "PC-10",
      DECISION: "PC-11",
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
      tbody.innerHTML = `<tr><td colspan="8" class="muted">該当する申込が見つかりませんでした。</td></tr>`;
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
            <td>${a.prescan_photo_count > 0 ? `<span class="badge badge-ok">あり</span>` : `<span class="badge badge-na">なし</span>`}</td>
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
        staff_id: state.staffId,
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
      body: JSON.stringify({ lock_route: route, staff_id: state.staffId }),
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
        staff_id: state.staffId,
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
        staff_id: state.staffId,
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
  const isIos = currentOsType() === "ios";
  const deviceWiped = (state.bundle.wipe_events || []).some((w) => w.target === "DEVICE" && w.result === "SUCCESS");

  document.getElementById("btn-run-internal-scan").textContent = isIos
    ? "pymobiledevice3 で自動取得（iPhone）"
    : "ADB＋検査アプリで自動取得（Android）";
  document.getElementById("int-autotest-title").textContent = isIos
    ? "自動テスト（iPhone：pymobiledevice3）"
    : "自動テスト（Android 11項目）";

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
  const isIos = currentOsType() === "ios";
  showAlert(
    isIos
      ? "pymobiledevice3 で iPhone の端末情報・セキュリティ・自動テストを取得しています..."
      : "ADBおよびAndroid検査アプリで端末情報・自動テストを取得しています...",
    "info"
  );
  try {
    const data = await apiFetch(`/inspections/${state.bundle.inspection.id}/internal-scan`, {
      method: "POST",
      body: JSON.stringify({ run_companion_app: !isIos, staff_id: state.staffId }),
    });
    state.bundle = data.bundle;
    renderInternalScreen();
    showAlert(
      isIos
        ? "iPhone 内部検査（pymobiledevice3）の取得が完了し、DBへ保存しました。"
        : "Android 内部検査（ADB＋自動テスト）の取得が完了し、DBへ保存しました。",
      "ok"
    );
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
      body: JSON.stringify({ purpose, ttl_minutes: 30, staff_id: state.staffId }),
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

const PUBLIC_URL_STORAGE_KEY = "inspection_public_base_url";

function getSavedPublicBaseUrl() {
  try {
    return (localStorage.getItem(PUBLIC_URL_STORAGE_KEY) || "").trim().replace(/\/+$/, "");
  } catch {
    return "";
  }
}

function resolveMobileSessionUrl(sessionData) {
  const override = getSavedPublicBaseUrl();
  if (override && sessionData?.path) {
    return `${override}${sessionData.path}`;
  }
  const host = (window.location.hostname || "").toLowerCase();
  if (
    window.location.protocol === "https:" &&
    host &&
    host !== "127.0.0.1" &&
    host !== "localhost" &&
    sessionData?.path
  ) {
    return `${window.location.origin}${sessionData.path}`;
  }
  return sessionData.url;
}

function syncPublicUrlInputs(sessionData) {
  const input = document.getElementById("input-public-base-url");
  const sellerSpan = document.getElementById("public-seller-url");
  const saved = getSavedPublicBaseUrl();
  if (input && document.activeElement !== input) {
    input.value = saved;
  }
  if (sellerSpan) {
    const base = saved || sessionData?.base_url || window.location.origin;
    sellerSpan.textContent = `${base.replace(/\/+$/, "")}/seller/`;
  }
}

function renderQrBox(sessionData) {
  const qrEl = document.getElementById("qr-container");
  const url = resolveMobileSessionUrl(sessionData);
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
  syncPublicUrlInputs(sessionData);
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
  document.getElementById("manual-items-body").innerHTML = getManualItems().map((item) => {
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
  for (const m of getManualItems()) {
    const checked = document.querySelector(`input[name="manual_${m.code}"]:checked`);
    if (checked) {
      items.push({ item_code: m.code, result: checked.value, value_text: `手動確認: ${checked.value}` });
    }
  }
  try {
    const data = await apiFetch(`/inspections/${state.bundle.inspection.id}/manual-results`, {
      method: "POST",
      body: JSON.stringify({ items, staff_id: state.staffId, advance_to_nfc: true }),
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
  document.getElementById("nfc-url-box").textContent = resolveMobileSessionUrl(sessionData);
  document.getElementById("link-open-nfc-test").href = sessionData.local_url;
}

function renderNfcFelicaStatus() {
  const eff = state.bundle?.effective_results || {};
  const isIos = currentOsType() === "ios";
  const felica = eff.FELICA;
  const nfc = eff.NFC_TAG;

  document.getElementById("felica-idm").textContent = isIos
    ? "NFCタグで代用（iPhone）"
    : felica?.value_text || "---- ---- ---- ----";
  document.getElementById("felica-result-badge").outerHTML = `<span id="felica-result-badge">${resultBadge(felica)}</span>`;
  document.getElementById("felica-note").textContent = isIos
    ? "iPhoneはFeliCaリーダー非対応のため右側のNFCタグ読み取りで確認してください"
    : felica?.note || "";
  document.getElementById("btn-disable-usb-debug").classList.toggle("hidden", isIos);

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
      body: JSON.stringify({ demo, timeout_seconds: 10, staff_id: state.staffId }),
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
      body: JSON.stringify({ result: "SUCCESS", note: "おサイフケータイご利用状況確認・データ消去済み", staff_id: state.staffId }),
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
  document.getElementById("nav-home").addEventListener("click", () => showScreen("PC-02"));
  document.getElementById("nav-inventory").addEventListener("click", () => showScreen("PC-13"));
  document.getElementById("nav-work-time").addEventListener("click", () => showScreen("PC-15"));
  document.getElementById("nav-users").addEventListener("click", () => showScreen("PC-16"));
  document.getElementById("nav-station").addEventListener("click", () => showScreen("PC-03", true));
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
  document.getElementById("btn-add-demo-ios").addEventListener("click", async () => {
    await apiFetch("/station/demo-ios-device", {
      method: "POST",
      body: JSON.stringify({
        product_type: "iPhone14,5",
        model_name: "iPhone 13",
        capacity_gb: 128,
        imei: "356789012345678",
        os_version: "iOS 17.5",
        battery_pct: 87,
        cycle_count: 412,
        has_passcode: false,
        has_mdm: false,
        is_supervised: false,
        has_jailbreak: false,
        region_info: "J/A",
        sim_ready: true,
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
  document.getElementById("btn-apply-public-url")?.addEventListener("click", () => {
    const raw = (document.getElementById("input-public-base-url")?.value || "").trim().replace(/\/+$/, "");
    if (raw && !/^https?:\/\/[^/\s]+$/i.test(raw)) {
      showAlert("公開URLは https://xxxx.trycloudflare.com のように「https://ドメイン」形式で入力してください。", "warn");
      return;
    }
    try {
      if (raw) localStorage.setItem(PUBLIC_URL_STORAGE_KEY, raw);
      else localStorage.removeItem(PUBLIC_URL_STORAGE_KEY);
    } catch {}
    if (state.webSession) renderQrBox(state.webSession);
    if (state.nfcSession) renderNfcBox(state.nfcSession);
    showAlert(raw ? `スマホ用QRコードの公開URLを ${raw} に切り替えました。` : "公開URL設定を解除しました。", "ok");
  });
  document.getElementById("btn-clear-public-url")?.addEventListener("click", () => {
    try {
      localStorage.removeItem(PUBLIC_URL_STORAGE_KEY);
    } catch {}
    const input = document.getElementById("input-public-base-url");
    if (input) input.value = "";
    if (state.webSession) renderQrBox(state.webSession);
    if (state.nfcSession) renderNfcBox(state.nfcSession);
    showAlert("公開URL設定を解除しました。", "info");
  });
  document.getElementById("btn-refresh-web-results").addEventListener("click", refreshInspectionBundle);
  document.getElementById("btn-save-manual-next").addEventListener("click", saveManualResultsAndNext);

  // PC-09
  document.getElementById("btn-read-felica-real").addEventListener("click", () => readFelica(false));
  document.getElementById("btn-read-felica-demo").addEventListener("click", () => readFelica(true));
  document.getElementById("btn-issue-nfc-session").addEventListener("click", () => issueWebSession("NFC"));
  document.getElementById("btn-refresh-nfc").addEventListener("click", refreshInspectionBundle);
  document.getElementById("btn-felica-wipe-done").addEventListener("click", markFelicaWipeDone);
  document.getElementById("btn-disable-usb-debug").addEventListener("click", disableUsbDebug);
  document.getElementById("btn-finish-android-flow").addEventListener("click", () => showScreen("PC-10"));

  // PC-10 外観検査
  document.getElementById("btn-vision-upload").addEventListener("click", () => {
    document.getElementById("vision-file-input").click();
  });
  document.getElementById("vision-file-input").addEventListener("change", handleVisionFileUpload);
  document.getElementById("btn-vision-demo-b").addEventListener("click", () => runVisionDemoCapture("grade_b", null));
  document.getElementById("btn-vision-demo-a").addEventListener("click", () => runVisionDemoCapture("grade_a", null));
  document.getElementById("btn-vision-demo-c").addEventListener("click", () => runVisionDemoCapture("grade_c", null));
  document.getElementById("btn-vision-retake-demo").addEventListener("click", () =>
    runVisionDemoCapture("retake_clean", state.selectedSlotNo)
  );
  document.getElementById("btn-vision-retake-btn").addEventListener("click", () =>
    runVisionDemoCapture("retake_clean", state.selectedSlotNo)
  );
  document.getElementById("btn-vision-reanalyze").addEventListener("click", reanalyzeAppearance);
  document.getElementById("btn-vision-confirm-grade").addEventListener("click", confirmAppearanceGrade);
  document.getElementById("btn-vision-toggle-boxes").addEventListener("click", toggleDefectBoxes);
  document.getElementById("btn-vision-toggle-enhanced").addEventListener("click", toggleEnhancedImage);
  document.getElementById("btn-open-pc21").addEventListener("click", () => showScreen("PC-21"));

  // PC-21 外観写真拡大
  document.getElementById("pc21-face-select").addEventListener("change", syncSlotFromPc21Select);
  document.getElementById("pc21-light-select").addEventListener("change", syncSlotFromPc21Select);
  document.getElementById("btn-pc21-prev").addEventListener("click", () => {
    state.selectedSlotNo = state.selectedSlotNo > 1 ? state.selectedSlotNo - 1 : 12;
    renderPc21Screen();
  });
  document.getElementById("btn-pc21-next").addEventListener("click", () => {
    state.selectedSlotNo = state.selectedSlotNo < 12 ? state.selectedSlotNo + 1 : 1;
    renderPc21Screen();
  });
  document.getElementById("btn-pc21-toggle-boxes").addEventListener("click", toggleDefectBoxes);
  document.getElementById("btn-pc21-toggle-enhanced").addEventListener("click", toggleEnhancedImage);

  // PC-11 総合判定・在庫登録
  document.getElementById("dec-carrier-result").addEventListener("change", () => {
    const val = document.getElementById("dec-carrier-result").value;
    document.getElementById("dec-restriction").textContent = `${val}（右で入力）`;
  });
  document.getElementById("btn-dec-refresh").addEventListener("click", loadDecisionScreen);
  document.getElementById("btn-register-inventory").addEventListener("click", registerInventory);

  showLogin();
});

// ------------------------------------------------------------------ PC-10 / PC-21: 外観検査
const VISION_FACES = ["前面", "背面", "上", "下", "左", "右"];
const DEFECT_JP = { SCRATCH: "傷", DENT: "へこみ", CRACK: "割れ" };

async function visionFetch(path, options = {}) {
  const res = await fetch(`${state.demo ? "/demo" : ""}${VISION_API}${path}`, {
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

async function loadAppearanceScreen() {
  if (!state.bundle?.inspection) return;
  try {
    state.appearance = await visionFetch(`/inspections/${state.bundle.inspection.id}`);
    renderAppearanceScreen();
  } catch (err) {
    showAlert(`外観検査データの読込に失敗しました: ${err.message}`, "ng");
  }
}

function renderAppearanceScreen() {
  const ap = state.appearance;
  if (!ap) return;

  const badge = document.getElementById("vision-engine-badge");
  badge.textContent = ap.gemini_configured
    ? `判定エンジン: ${ap.engine_mode}`
    : `判定エンジン: ${ap.engine_mode}（.envにGEMINI_API_KEY設定で高精度化）`;

  document.getElementById("vision-capture-title").textContent = `撮影（12枚中 ${ap.captured_count}枚／採用 ${ap.accepted_count}枚）`;

  // 2行（上からの光・横からの光）× 6列（前面〜右）のマトリクスを描画（資料PC-10準拠）
  const matrix = document.getElementById("vision-slot-matrix");
  let html = `<div></div>` + VISION_FACES.map((f) => `<div class="slot-col-head">${f}</div>`).join("");

  const lightRows = [
    { label: "上からの光", offset: 0 },
    { label: "横からの光", offset: 1 },
  ];
  for (const row of lightRows) {
    html += `<div class="slot-row-head">${row.label}</div>`;
    for (let fIdx = 0; fIdx < 6; fIdx++) {
      const slotNo = fIdx * 2 + 1 + row.offset;
      const slotObj = ap.slots_detail?.[String(slotNo)];
      const photo = slotObj?.photo;
      const isSelected = state.selectedSlotNo === slotNo;
      const isRetake = photo?.quality_status === "RETAKE_NEEDED";
      const cls = `slot-tile ${isSelected ? "selected" : ""} ${isRetake ? "retake" : ""}`;
      let inner = `<span>未撮影</span>`;
      if (isRetake) {
        inner = `<span>撮り直し</span>`;
      } else if (photo) {
        const dCount = (photo.defects || []).length;
        const dot = dCount > 0 ? `<span class="slot-defect-dot">${dCount}</span>` : "";
        inner = `<img src="${photo.image_url}&_t=${photo.id}" alt="slot ${slotNo}" />${dot}`;
        // image_urlにはまだクエリがないので ?t= にする
        inner = `<img src="${photo.image_url}?t=${photo.id}" alt="slot ${slotNo}" />${dot}`;
      }
      html += `<div class="${cls}" onclick="selectVisionSlot(${slotNo})" title="${escapeHtml(slotObj?.display_name || "")}">${inner}</div>`;
    }
  }
  matrix.innerHTML = html;

  // 自動判定サマリー
  document.getElementById("vision-ai-grade").textContent = ap.ai_grade || "-";
  const dc = ap.defect_counts || { SCRATCH: 0, DENT: 0, CRACK: 0 };
  document.getElementById("vision-defect-summary").textContent =
    `見つけた箇所：${ap.total_defects}（傷 ${dc.SCRATCH}・へこみ ${dc.DENT}）`;
  document.getElementById("vision-crack-summary").innerHTML = ap.has_crack
    ? `<span class="badge badge-ng">割れ：あり（${dc.CRACK}件・販売基準要確認）</span>`
    : `割れ：なし`;
  document.getElementById("vision-grade-reason-text").textContent = ap.grade_explanation || "";

  const selGrade = document.getElementById("vision-verified-grade");
  if (ap.verified_grade) {
    selGrade.value = ap.verified_grade;
  } else if (ap.ai_grade) {
    selGrade.value = ap.ai_grade;
  }
  if (ap.grade_reason && !document.getElementById("vision-grade-reason").value) {
    document.getElementById("vision-grade-reason").value = ap.grade_reason;
  }

  renderVisionPreview("vision-preview-stage", "vision-preview-title", "vision-selected-photo-meta");
  syncVisionToggleLabels();
}

window.selectVisionSlot = function (slotNo) {
  state.selectedSlotNo = slotNo;
  renderAppearanceScreen();
};

function renderVisionPreview(stageId, titleId, metaId) {
  const ap = state.appearance;
  const stage = document.getElementById(stageId);
  if (!ap || !stage) return;
  const slotObj = ap.slots_detail?.[String(state.selectedSlotNo)];
  const photo = slotObj?.photo;

  if (titleId) {
    const t = document.getElementById(titleId);
    if (t) t.textContent = slotObj?.display_name || `スロット ${state.selectedSlotNo}`;
  }
  if (metaId) {
    const m = document.getElementById(metaId);
    if (m) {
      m.textContent = photo
        ? `試行 #${photo.attempt_no} ／ 品質: ${photo.quality_status} ／ 解析: ${photo.analysis_status} ／ 検出: ${(photo.defects || []).length}件`
        : "この枠はまだ撮影されていません。";
    }
  }

  if (!photo) {
    stage.innerHTML = `<div class="muted">この枠にはまだ写真がありません。「選択枠に写真をアップロード」または「デモ撮影」を実行してください。</div>`;
    return;
  }

  const src = state.showEnhancedImage
    ? `${photo.enhanced_image_url}&t=${photo.id}`
    : `${photo.image_url}?t=${photo.id}`;

  let boxesHtml = "";
  if (state.showDefectBoxes && photo.quality_status === "ACCEPTED") {
    boxesHtml = (photo.defects || [])
      .map((d) => {
        const dt = String(d.defect_type || "SCRATCH").toUpperCase();
        const cls = dt === "DENT" ? "dent" : dt === "CRACK" ? "crack" : "";
        const label = `${DEFECT_JP[dt] || dt} ${Number(d.confidence).toFixed(2)}`;
        return `
          <div class="defect-box ${cls}" style="left:${(d.x * 100).toFixed(2)}%;top:${(d.y * 100).toFixed(2)}%;width:${(d.width * 100).toFixed(2)}%;height:${(d.height * 100).toFixed(2)}%;">
            <span class="defect-tag">${escapeHtml(label)}</span>
          </div>
        `;
      })
      .join("");
  }

  const retakeBanner =
    photo.quality_status === "RETAKE_NEEDED"
      ? `<div class="alert alert-ng" style="position:absolute;bottom:8px;left:8px;right:8px;margin:0;padding:8px 12px;">暗い・ぶれた写真と判定されました。「撮り直す」から再撮影してください。</div>`
      : "";

  stage.innerHTML = `
    <div class="preview-wrap">
      <img src="${src}" alt="appearance photo" />
      <div class="defect-overlay">${boxesHtml}</div>
    </div>
    ${retakeBanner}
  `;
}

function syncVisionToggleLabels() {
  const bTxt = `傷の表示：${state.showDefectBoxes ? "オン" : "オフ"}`;
  const eTxt = `傷強調：${state.showEnhancedImage ? "オン" : "オフ"}`;
  ["btn-vision-toggle-boxes", "btn-pc21-toggle-boxes"].forEach((id) => {
    const el = document.getElementById(id);
    if (el) el.textContent = bTxt;
  });
  ["btn-vision-toggle-enhanced", "btn-pc21-toggle-enhanced"].forEach((id) => {
    const el = document.getElementById(id);
    if (el) el.textContent = eTxt;
  });
}

function toggleDefectBoxes() {
  state.showDefectBoxes = !state.showDefectBoxes;
  syncVisionToggleLabels();
  if (state.currentScreen === "PC-10") {
    renderVisionPreview("vision-preview-stage", "vision-preview-title", "vision-selected-photo-meta");
  } else if (state.currentScreen === "PC-21") {
    renderPc21Screen();
  }
}

function toggleEnhancedImage() {
  state.showEnhancedImage = !state.showEnhancedImage;
  syncVisionToggleLabels();
  if (state.currentScreen === "PC-10") {
    renderVisionPreview("vision-preview-stage", "vision-preview-title", "vision-selected-photo-meta");
  } else if (state.currentScreen === "PC-21") {
    renderPc21Screen();
  }
}

async function handleVisionFileUpload(event) {
  const file = event.target.files?.[0];
  event.target.value = "";
  if (!file || !state.bundle?.inspection) return;

  showAlert(`スロット ${state.selectedSlotNo} の画像をアップロードして解析しています...`, "info");
  const reader = new FileReader();
  reader.onload = async () => {
    try {
      const data = await visionFetch(`/inspections/${state.bundle.inspection.id}/photos`, {
        method: "POST",
        body: JSON.stringify({
          slot_no: state.selectedSlotNo,
          image_base64: reader.result,
          filename: file.name,
          staff_id: state.staffId,
        }),
      });
      state.appearance = data.appearance;
      renderAppearanceScreen();
      if (data.quality.quality_status === "RETAKE_NEEDED") {
        showAlert(`撮り直しが必要です：${data.quality.reason}`, "warn");
      } else {
        showAlert(`解析完了（エンジン: ${data.engine_used}）。品質OK・AI等級を更新しました。`, "ok");
      }
    } catch (err) {
      showAlert(`アップロード解析エラー: ${err.message}`, "ng");
    }
  };
  reader.readAsDataURL(file);
}

async function runVisionDemoCapture(scenario, slotNo) {
  if (!state.bundle?.inspection) return;
  showAlert(slotNo ? `スロット ${slotNo} を撮り直し＆再解析中...` : "12枚のデモ撮影・品質チェック・傷解析を実行中...", "info");
  try {
    const data = await visionFetch(`/inspections/${state.bundle.inspection.id}/demo-capture`, {
      method: "POST",
      body: JSON.stringify({ scenario, slot_no: slotNo, staff_id: state.staffId }),
    });
    state.appearance = data.appearance;
    renderAppearanceScreen();
    showAlert(
      slotNo
        ? `スロット ${slotNo} の撮り直しが完了しました（R06: 新試行として採用更新）。`
        : `12枚の撮影・自動解析が完了しました（AI判定等級: ${data.appearance.ai_grade}）。`,
      "ok"
    );
  } catch (err) {
    showAlert(`デモ撮影エラー: ${err.message}`, "ng");
  }
}

async function reanalyzeAppearance() {
  if (!state.bundle?.inspection) return;
  showAlert("採用中の外観写真をすべて再解析しています...", "info");
  try {
    const data = await visionFetch(`/inspections/${state.bundle.inspection.id}/analyze`, { method: "POST" });
    state.appearance = data.appearance;
    renderAppearanceScreen();
    showAlert(`再解析が完了しました（AI等級: ${data.appearance.ai_grade}）。`, "ok");
  } catch (err) {
    showAlert(`再解析エラー: ${err.message}`, "ng");
  }
}

async function confirmAppearanceGrade() {
  if (!state.bundle?.inspection) return;
  const verifiedGrade = document.getElementById("vision-verified-grade").value;
  const gradeReason = document.getElementById("vision-grade-reason").value.trim() || null;
  try {
    const data = await visionFetch(`/inspections/${state.bundle.inspection.id}/confirm-grade`, {
      method: "POST",
      body: JSON.stringify({ verified_grade: verifiedGrade, grade_reason: gradeReason, staff_id: state.staffId }),
    });
    state.bundle = data.bundle;
    state.appearance = data.appearance;
    renderAppearanceScreen();
    showScreen("PC-11");
    showAlert(`外観等級「${verifiedGrade}」を確定しました。続いて総合判定・在庫登録を行ってください。`, "ok");
  } catch (err) {
    showAlert(`等級確定エラー: ${err.message}`, "ng");
  }
}

function renderPc21Screen() {
  if (!state.appearance) return;
  const fIdx = Math.floor((state.selectedSlotNo - 1) / 2);
  const lIdx = (state.selectedSlotNo - 1) % 2;
  document.getElementById("pc21-face-select").value = String(fIdx);
  document.getElementById("pc21-light-select").value = String(lIdx);
  const slotObj = state.appearance.slots_detail?.[String(state.selectedSlotNo)];
  document.getElementById("pc21-title").textContent =
    `外観写真の拡大 ／ ${slotObj?.display_name || `スロット ${state.selectedSlotNo}`}`;
  renderVisionPreview("pc21-preview-stage", null, null);
  syncVisionToggleLabels();
}

function syncSlotFromPc21Select() {
  const fIdx = Number(document.getElementById("pc21-face-select").value);
  const lIdx = Number(document.getElementById("pc21-light-select").value);
  state.selectedSlotNo = fIdx * 2 + 1 + lIdx;
  renderPc21Screen();
}

// ------------------------------------------------------------------ PC-11 / PC-12: 総合判定・在庫登録
const SCREEN_RETURN_LABELS = {
  "PC-07": "内部検査に戻る",
  "PC-08": "動作テストに戻る",
  "PC-09": "NFC・FeliCaに戻る",
  "PC-10": "外観検査に戻る",
};

function renderInspectionLinks(containerId, items) {
  const container = document.getElementById(containerId);
  container.replaceChildren();
  for (const screen of new Set(items.map((item) => item.screen_id))) {
    const button = document.createElement("button");
    button.className = "btn btn-sm";
    button.textContent = SCREEN_RETURN_LABELS[screen] || screen;
    button.addEventListener("click", () => showScreen(screen));
    container.append(button);
  }
}

async function loadDecisionScreen() {
  if (!state.bundle?.inspection) return;
  try {
    state.decision = await apiFetch(`/inspections/${state.bundle.inspection.id}/decision-summary`);
    if (state.decision.inventory) {
      state.registeredInventory = state.decision.inventory;
      showScreen("PC-12");
      return;
    }
    renderDecisionScreen();
  } catch (err) {
    showAlert(`総合判定の読込に失敗しました: ${err.message}`, "ng");
  }
}

function renderDecisionScreen() {
  const d = state.decision;
  if (!d) return;

  const restVal = document.getElementById("dec-carrier-result").value || "○";
  document.getElementById("dec-restriction").textContent = `${restVal}（右で入力）`;

  const simLock = d.sim_lock;
  document.getElementById("dec-simlock").innerHTML = simLock
    ? `${resultBadge(simLock)} <span class="muted">${escapeHtml(simLock.value_text || "")}</span>`
    : `<span class="badge badge-warn">未確認</span>`;

  document.getElementById("dec-crack").innerHTML = d.has_crack
    ? `<span class="badge badge-ng">あり（要確認）</span>`
    : `<span class="badge badge-ok">なし</span>`;

  document.getElementById("dec-battery").textContent =
    d.battery_pct != null ? `最大容量 ${d.battery_pct}%` : "取得不可／未スキャン";

  const unconfirmed = d.unconfirmed_items || [];
  document.getElementById("dec-functions").innerHTML =
    unconfirmed.length === 0
      ? `<span class="badge badge-ok">必須項目は確認済み</span>`
      : `<span class="badge badge-warn">未確認 ${unconfirmed.length} 件</span>`;

  const optionalMissing = d.unconfirmed_optional_items || [];
  document.getElementById("dec-optional-row").classList.toggle("hidden", optionalMissing.length === 0);
  document.getElementById("dec-optional-missing").textContent = optionalMissing.map((item) => item.label).join("、");
  renderInspectionLinks("dec-optional-actions", optionalMissing);

  document.getElementById("dec-appearance-grade").textContent = d.verified_grade
    ? `${d.verified_grade}（確定済み）`
    : "未確定（外観検査で確定してください）";

  if (d.verified_grade) {
    document.getElementById("dec-sale-grade").value = d.verified_grade;
  }
  const buyEl = document.getElementById("dec-buy-yen");
  if (!buyEl.value && d.suggested_buy_yen != null) {
    buyEl.value = String(d.suggested_buy_yen);
  }
  const sellEl = document.getElementById("dec-sell-yen");
  if (!sellEl.value && d.suggested_buy_yen != null) {
    sellEl.value = String(Math.round((d.suggested_buy_yen * 1.45) / 100) * 100);
  }

  // 未確認警告枠（資料PC-11点線ボックス）
  const warnBox = document.getElementById("dec-unconfirmed-box");
  document.getElementById("btn-register-inventory").disabled = !d.can_register;
  if (unconfirmed.length > 0) {
    warnBox.classList.remove("hidden");
    document.getElementById("dec-unconfirmed-text").textContent = unconfirmed.map((u) => u.label).join("、");
    renderInspectionLinks("dec-unconfirmed-actions", unconfirmed);
  } else {
    warnBox.classList.add("hidden");
  }
}

async function registerInventory() {
  if (!state.bundle?.inspection) return;
  const carrier = document.getElementById("dec-carrier").value;
  const carrierResult = document.getElementById("dec-carrier-result").value;
  const buyRaw = document.getElementById("dec-buy-yen").value.trim();
  const sellRaw = document.getElementById("dec-sell-yen").value.trim();
  const saleGrade = document.getElementById("dec-sale-grade").value;

  if (buyRaw === "" || Number(buyRaw) < 0 || !Number.isInteger(Number(buyRaw))) {
    showAlert("買取価格（円）を0以上の整数で入力してください（R08必須）。", "ng");
    return;
  }
  if (sellRaw === "" || Number(sellRaw) < 0 || !Number.isInteger(Number(sellRaw))) {
    showAlert("販売価格（円）を0以上の整数で入力してください（R08必須）。", "ng");
    return;
  }

  try {
    const data = await apiFetch(`/inspections/${state.bundle.inspection.id}/register-inventory`, {
      method: "POST",
      body: JSON.stringify({
        carrier,
        carrier_result: carrierResult,
        buy_amount_yen: Number(buyRaw),
        sell_amount_yen: Number(sellRaw),
        sale_grade: saleGrade,
        staff_id: state.staffId,
      }),
    });
    state.bundle = data.bundle;
    state.registeredInventory = data.inventory;
    showScreen("PC-12");
  } catch (err) {
    showAlert(`在庫登録エラー: ${err.message}`, "ng");
  }
}

function renderCompletionScreen() {
  const inv = state.registeredInventory || state.decision?.inventory;
  const insp = state.bundle?.inspection;
  if (!inv) return;
  document.getElementById("done-inventory-code").textContent = inv.inventory_code;
  document.getElementById("done-model").textContent = insp?.model_name || "-";
  document.getElementById("done-imei").textContent = insp?.imei || "-";
  document.getElementById("done-sale-grade").textContent = `${inv.sale_grade}（外観確定等級: ${insp?.verified_grade || "-"}）`;
  document.getElementById("done-prices").textContent =
    `買取 ${Number(inv.buy_amount_yen).toLocaleString()}円 ／ 販売 ${Number(inv.sell_amount_yen).toLocaleString()}円`;
  document.getElementById("done-status").textContent = `検査済 (${inv.status}) ／ 三つ星: 判定待ち (${inv.three_star_status})`;
}
