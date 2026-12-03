/**
 * 端末側 Web検査ページ（WP-01〜WP-04）ロジック
 * DBルール R12（submission_key による同一再送冪等性・期限切れ検証）に対応。
 */

const params = new URLSearchParams(window.location.search);
const token = params.get("token") || "";

const webState = {
  session: null,
  submissionKey: `sub-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`,
  results: {
    display: "UNKNOWN",
    touch: "UNKNOWN",
    camera: "UNKNOWN",
    speaker: "UNKNOWN",
    mic: "UNKNOWN",
  },
  facingMode: "environment",
  stream: null,
  torchOn: false,
  mediaRecorder: null,
  audioChunks: [],
  recordedBlobUrl: null,
};

const LABEL_MAP = { PASS: "正常", FAIL: "異常", UNKNOWN: "未確認" };

function openView(wpId) {
  document.querySelectorAll(".wp-view").forEach((el) => el.classList.add("hidden"));
  document.getElementById(`view-${wpId}`).classList.remove("hidden");
  document.getElementById("wp-badge").textContent = wpId;
  const titles = {
    "WP-01": "Web検査",
    "WP-02": "画面・タッチ検査",
    "WP-03": "カメラと音声の確認",
    "WP-04": "Web検査の送信結果",
  };
  document.getElementById("wp-title").textContent = titles[wpId] || "Web検査";
  refreshSummaryPills();
}
window.openView = openView;

function openCameraAudio() {
  openView("WP-03");
}
window.openCameraAudio = openCameraAudio;

function refreshSummaryPills() {
  const doneCount = Object.values(webState.results).filter((v) => v === "PASS" || v === "FAIL").length;
  document.getElementById("progress-count").textContent = String(doneCount);

  const dtStatus =
    webState.results.display === "PASS" && webState.results.touch === "PASS"
      ? "PASS"
      : webState.results.display === "FAIL" || webState.results.touch === "FAIL"
      ? "FAIL"
      : "UNKNOWN";
  setPill("pill-display-touch", dtStatus);
  setPill("pill-camera", webState.results.camera);
  setPill("pill-speaker", webState.results.speaker);
  setPill("pill-mic", webState.results.mic);

  document.querySelectorAll(".judge-group").forEach((grp) => {
    const target = grp.getAttribute("data-target");
    const val = webState.results[target];
    grp.querySelectorAll(".judge-btn").forEach((btn) => {
      btn.className = "judge-btn";
      if (btn.getAttribute("data-val") === val) {
        btn.classList.add(`selected-${val}`);
      }
    });
  });
}

function setPill(id, val) {
  const el = document.getElementById(id);
  el.textContent = LABEL_MAP[val] || "未確認";
  el.className = `status-pill ${val}`;
}

// ------------------------------------------------------------------ WP-02: 全画面単色・タッチマス目
function openFullColor(hex) {
  const overlay = document.getElementById("fullscreen-color");
  overlay.style.background = hex;
  overlay.classList.remove("hidden");
  if (overlay.requestFullscreen) {
    overlay.requestFullscreen().catch(() => {});
  }
}
window.openFullColor = openFullColor;

function closeFullColor() {
  const overlay = document.getElementById("fullscreen-color");
  overlay.classList.add("hidden");
  if (document.fullscreenElement && document.exitFullscreen) {
    document.exitFullscreen().catch(() => {});
  }
}
window.closeFullColor = closeFullColor;

function buildTouchGrid() {
  const grid = document.getElementById("touch-grid");
  grid.innerHTML = "";
  const total = 30;
  for (let i = 0; i < total; i++) {
    const cell = document.createElement("div");
    cell.className = "touch-cell";
    grid.appendChild(cell);
  }
  updateRemainingCells();

  const markAtPoint = (clientX, clientY) => {
    const el = document.elementFromPoint(clientX, clientY);
    if (el && el.classList.contains("touch-cell") && !el.classList.contains("touched")) {
      el.classList.add("touched");
      updateRemainingCells();
    }
  };

  let pointerDown = false;
  grid.addEventListener("pointerdown", (e) => {
    pointerDown = true;
    markAtPoint(e.clientX, e.clientY);
  });
  grid.addEventListener("pointermove", (e) => {
    if (pointerDown) markAtPoint(e.clientX, e.clientY);
  });
  window.addEventListener("pointerup", () => {
    pointerDown = false;
  });
}

function updateRemainingCells() {
  const remaining = document.querySelectorAll(".touch-cell:not(.touched)").length;
  document.getElementById("remaining-cells").textContent = String(remaining);
  if (remaining === 0 && webState.results.touch === "UNKNOWN") {
    webState.results.touch = "PASS";
    refreshSummaryPills();
  }
}

// ------------------------------------------------------------------ WP-03: カメラ・ライト・音・マイク
async function startCamera() {
  stopCamera();
  try {
    webState.stream = await navigator.mediaDevices.getUserMedia({
      video: { facingMode: webState.facingMode },
      audio: false,
    });
    document.getElementById("camera-video").srcObject = webState.stream;
  } catch (err) {
    alert(`カメラを起動できませんでした: ${err.message}`);
  }
}

function stopCamera() {
  if (webState.stream) {
    webState.stream.getTracks().forEach((t) => t.stop());
    webState.stream = null;
  }
}

function closeCameraAndReturn() {
  stopCamera();
  openView("WP-01");
}
window.closeCameraAndReturn = closeCameraAndReturn;

async function toggleTorch() {
  if (!webState.stream) return;
  const track = webState.stream.getVideoTracks()[0];
  if (!track) return;
  webState.torchOn = !webState.torchOn;
  try {
    await track.applyConstraints({ advanced: [{ torch: webState.torchOn }] });
  } catch (_) {
    alert("このブラウザ／端末ではライト制御が非対応です。標準カメラ等で確認してください。");
  }
}

function playTestTone() {
  const AudioCtx = window.AudioContext || window.webkitAudioContext;
  const ctx = new AudioCtx();
  const osc = ctx.createOscillator();
  const gain = ctx.createGain();
  osc.type = "sine";
  osc.frequency.value = 880;
  gain.gain.value = 0.25;
  osc.connect(gain);
  gain.connect(ctx.destination);
  osc.start();
  setTimeout(() => {
    osc.stop();
    ctx.close();
  }, 800);
}

async function startMicRecord() {
  try {
    const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    webState.audioChunks = [];
    webState.mediaRecorder = new MediaRecorder(stream);
    webState.mediaRecorder.ondataavailable = (e) => webState.audioChunks.push(e.data);
    webState.mediaRecorder.onstop = () => {
      const blob = new Blob(webState.audioChunks, { type: "audio/webm" });
      webState.recordedBlobUrl = URL.createObjectURL(blob);
      document.getElementById("btn-rec-play").disabled = false;
      document.getElementById("mic-status").textContent = "録音完了。再生して確認してください。";
      stream.getTracks().forEach((t) => t.stop());
    };
    webState.mediaRecorder.start();
    document.getElementById("btn-rec-start").disabled = true;
    document.getElementById("btn-rec-stop").disabled = false;
    document.getElementById("mic-status").textContent = "録音中...";
  } catch (err) {
    document.getElementById("mic-status").textContent = `マイク起動失敗: ${err.message}`;
  }
}

function stopMicRecord() {
  if (webState.mediaRecorder && webState.mediaRecorder.state !== "inactive") {
    webState.mediaRecorder.stop();
  }
  document.getElementById("btn-rec-start").disabled = false;
  document.getElementById("btn-rec-stop").disabled = true;
}

function playMicRecord() {
  if (!webState.recordedBlobUrl) return;
  const audio = new Audio(webState.recordedBlobUrl);
  audio.play();
}

// ------------------------------------------------------------------ WP-04: 結果送信（R12 冪等再送対応）
async function submitResults() {
  if (!token) {
    showSubmitFail("URLにセッショントークンがありません。PCのQRコードから開き直してください。");
    return;
  }
  const items = [
    { item_code: "DISPLAY_UNIFORMITY", result: webState.results.display, value_text: `Web確認:${webState.results.display}` },
    { item_code: "LCD_CRACK", result: webState.results.display, value_text: `Web確認:${webState.results.display}` },
    { item_code: "TOUCHSCREEN", result: webState.results.touch, value_text: `Web確認:${webState.results.touch}` },
    { item_code: "CAMERA_REAR", result: webState.results.camera, value_text: `Web確認:${webState.results.camera}` },
    { item_code: "CAMERA_FRONT", result: webState.results.camera, value_text: `Web確認:${webState.results.camera}` },
    { item_code: "FLASH", result: webState.results.camera, value_text: `Web確認:${webState.results.camera}` },
    { item_code: "SPEAKER", result: webState.results.speaker, value_text: `Web確認:${webState.results.speaker}` },
    { item_code: "MICROPHONE", result: webState.results.mic, value_text: `Web確認:${webState.results.mic}` },
  ];

  try {
    const res = await fetch(`/api/android/web-sessions/${encodeURIComponent(token)}/submit`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        submission_key: webState.submissionKey,
        items,
      }),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      throw new Error(data?.detail?.message || `HTTP ${res.status}`);
    }
    document.getElementById("result-ok-card").classList.remove("hidden");
    document.getElementById("result-fail-card").classList.add("hidden");
    document.getElementById("res-app-no").textContent = webState.session?.application_no || `検査ID #${webState.session?.inspection_id || "-"}`;
    document.getElementById("res-summary-list").innerHTML = `
      <li>画面・タッチ：${LABEL_MAP[webState.results.display]} / ${LABEL_MAP[webState.results.touch]}</li>
      <li>カメラ・ライト：${LABEL_MAP[webState.results.camera]}</li>
      <li>スピーカー：${LABEL_MAP[webState.results.speaker]}</li>
      <li>マイク：${LABEL_MAP[webState.results.mic]}</li>
    `;
    openView("WP-04");
  } catch (err) {
    showSubmitFail(err.message);
  }
}

function showSubmitFail(message) {
  document.getElementById("result-ok-card").classList.add("hidden");
  document.getElementById("result-fail-card").classList.remove("hidden");
  document.getElementById("res-error-msg").textContent = message;
  openView("WP-04");
}

// ------------------------------------------------------------------ 初期化
async function init() {
  buildTouchGrid();
  document.querySelectorAll(".judge-group").forEach((grp) => {
    const target = grp.getAttribute("data-target");
    grp.querySelectorAll(".judge-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        webState.results[target] = btn.getAttribute("data-val");
        refreshSummaryPills();
      });
    });
  });

  document.getElementById("btn-reset-grid").addEventListener("click", buildTouchGrid);
  document.getElementById("btn-start-camera").addEventListener("click", startCamera);
  document.getElementById("btn-switch-camera").addEventListener("click", () => {
    webState.facingMode = webState.facingMode === "environment" ? "user" : "environment";
    startCamera();
  });
  document.getElementById("btn-toggle-torch").addEventListener("click", toggleTorch);
  document.getElementById("btn-play-tone").addEventListener("click", playTestTone);
  document.getElementById("btn-rec-start").addEventListener("click", startMicRecord);
  document.getElementById("btn-rec-stop").addEventListener("click", stopMicRecord);
  document.getElementById("btn-rec-play").addEventListener("click", playMicRecord);
  document.getElementById("btn-submit-all").addEventListener("click", submitResults);
  document.getElementById("btn-resubmit").addEventListener("click", submitResults);

  if (!token) {
    document.getElementById("dev-model").textContent = "トークン未指定（デモ表示）";
    return;
  }
  try {
    const res = await fetch(`/api/android/web-sessions/${encodeURIComponent(token)}`);
    const data = await res.json();
    if (!res.ok) throw new Error(data?.detail?.message || "セッション取得エラー");
    webState.session = data.session;
    document.getElementById("dev-model").textContent = data.session.model_name || "Android端末";
    document.getElementById("dev-app-no").textContent = data.session.application_no || `検査ID #${data.session.inspection_id}`;
    if (data.session.is_expired) {
      showSubmitFail("有効期限が切れています。PCから検査をやり直してください。");
    }
  } catch (err) {
    showSubmitFail(err.message);
  }
}

document.addEventListener("DOMContentLoaded", init);
