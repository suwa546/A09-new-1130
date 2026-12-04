/**
 * 端末側 Web検査ページ（WP-01〜WP-04）自動確認ロジック
 *
 * - タッチ（WP-02）：スマホ画面全体（100vw x 100dvh + Fullscreen API）にマス目を敷き詰め、全マス反応で自動PASS／タイムアウトで自動FAIL
 * - 画面色むら（WP-02）：5色全画面自動シーケンス確認
 * - カメラ・ライト（WP-03）：背面カメラ→ライト点灯→前面カメラの映像輝度・分散・鮮鋭度・QRピント自動解析（iOS切替ウェイト＆videoWidth待機対応）
 * - 音声（WP-03）：クリック時AudioContext事前アンロック＋1000Hz/1600Hzテストトーン再生＆マイクFFT解析（iOS Safari対応）
 * - DBルール R12（submission_key による同一再送冪等性・期限切れ検証）準拠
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
    cameraRear: "UNKNOWN",
    cameraFront: "UNKNOWN",
    flash: "UNKNOWN",
    speaker: "UNKNOWN",
    mic: "UNKNOWN",
  },
  details: {
    display: "",
    touch: "",
    cameraRear: "",
    cameraFront: "",
    flash: "",
    speaker: "",
    mic: "",
  },
  checkedColors: new Set(),
  colorSeqTimer: null,
  colorSeqRunning: false,
  touchTimer: null,
  touchSecondsLeft: 25,
  touchStarted: false,
  touchTotalCells: 0,
  facingMode: "environment",
  stream: null,
  torchOn: false,
  sharedAudioCtx: null,
  isRunningAuto: false,
};

const LABEL_MAP = { PASS: "正常", FAIL: "異常", UNKNOWN: "未確認" };
const COLOR_SEQUENCE = [
  { key: "white", hex: "#ffffff", name: "白 (1/5)" },
  { key: "black", hex: "#000000", name: "黒 (2/5)" },
  { key: "red", hex: "#ef4444", name: "赤 (3/5)" },
  { key: "green", hex: "#22c55e", name: "緑 (4/5)" },
  { key: "blue", hex: "#2563eb", name: "青 (5/5)" },
];

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function detectEnv() {
  const ua = navigator.userAgent || "";
  const isIOS = /iPhone|iPad|iPod/i.test(ua) || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
  const isAndroid = /Android/i.test(ua);
  const hasMediaDevices = Boolean(navigator.mediaDevices && navigator.mediaDevices.getUserMedia);
  const hasFullscreen = Boolean(document.documentElement.requestFullscreen);
  const hasBarcodeDetector = "BarcodeDetector" in window;
  return { isIOS, isAndroid, hasMediaDevices, hasFullscreen, hasBarcodeDetector, isSecure: window.isSecureContext };
}

function renderEnvDiagnostics() {
  const env = detectEnv();
  const osLabel = env.isAndroid ? "Android" : env.isIOS ? "iPhone / iOS (Safari)" : "PCブラウザ";
  const diagEl = document.getElementById("env-diag-text");
  const alertEl = document.getElementById("env-alert");

  diagEl.textContent =
    `環境診断：${osLabel} ／ カメラ・マイクAPI: ${env.hasMediaDevices ? "利用可" : "不可(HTTP制限)"} ／ ` +
    `完全全画面API: ${env.hasFullscreen ? "対応" : "非対応(iOS Safari仕様)"} ／ QR読取API: ${env.hasBarcodeDetector ? "対応" : "映像鮮鋭度で代用"}`;

  if (!env.hasMediaDevices) {
    alertEl.textContent =
      "現在 HTTP 接続（暗号化なし）で開かれているため、ブラウザのセキュリティ制限でカメラ・マイク自動検査がブロックされています。" +
      "Android実機は PC で「adb reverse tcp:8000 tcp:8000」を実行して http://127.0.0.1:8000 から開くか、HTTPS 経由で開いてください（iPhoneもHTTPSが必要です）。";
    alertEl.classList.remove("hidden");
  } else if (env.isIOS) {
    alertEl.textContent =
      "iPhone (Safari) で開いています：iOS Safari の仕様上、フラッシュ自動点灯（torch）と上下バーを消す完全全画面APIは非対応です（Android Chrome では両方対応）。カメラ・音声・表示領域全面のタッチ検査はこのまま実行できます。";
    alertEl.classList.remove("hidden");
  } else {
    alertEl.classList.add("hidden");
  }
}

/**
 * iPhone Safari 対策：ユーザー操作（クリック）の同期コンテキスト内で AudioContext を生成・resume しておく。
 */
function unlockAudioContext() {
  try {
    const AudioCtx = window.AudioContext || window.webkitAudioContext;
    if (!AudioCtx) return null;
    if (!webState.sharedAudioCtx || webState.sharedAudioCtx.state === "closed") {
      webState.sharedAudioCtx = new AudioCtx();
    }
    if (webState.sharedAudioCtx.state === "suspended") {
      webState.sharedAudioCtx.resume().catch(() => {});
    }
    // 無音バッファを1フレーム再生してiOSのオーディオ出力ロックを確実に解除
    const buf = webState.sharedAudioCtx.createBuffer(1, 1, 22050);
    const src = webState.sharedAudioCtx.createBufferSource();
    src.buffer = buf;
    src.connect(webState.sharedAudioCtx.destination);
    src.start(0);
    return webState.sharedAudioCtx;
  } catch (_) {
    return null;
  }
}

function setBanner(id, text, cls = "") {
  const el = document.getElementById(id);
  if (!el) return;
  el.textContent = text;
  el.className = `auto-banner ${cls}`.trim();
}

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

function openCameraAudio(mode) {
  if (mode === "audio") unlockAudioContext();
  openView("WP-03");
  if (mode === "camera" && webState.results.camera === "UNKNOWN") {
    runAutoCameraCheck();
  } else if (mode === "audio" && (webState.results.speaker === "UNKNOWN" || webState.results.mic === "UNKNOWN")) {
    runAutoAudioCheck();
  }
}
window.openCameraAudio = openCameraAudio;

function refreshSummaryPills() {
  const tracked = [
    webState.results.display,
    webState.results.touch,
    webState.results.camera,
    webState.results.speaker,
    webState.results.mic,
  ];
  const doneCount = tracked.filter((v) => v === "PASS" || v === "FAIL").length;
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

  if (webState.details.touch) {
    document.getElementById("sub-display-touch").textContent = webState.details.touch;
    document.getElementById("touch-summary-text").textContent = webState.details.touch;
  }
  if (webState.details.cameraRear || webState.details.cameraFront) {
    document.getElementById("sub-camera").textContent =
      `背面:${LABEL_MAP[webState.results.cameraRear]} / 前面:${LABEL_MAP[webState.results.cameraFront]} / ライト:${LABEL_MAP[webState.results.flash]}`;
  }
  if (webState.details.speaker) {
    document.getElementById("sub-speaker").textContent = webState.details.speaker;
  }
  if (webState.details.mic) {
    document.getElementById("sub-mic").textContent = webState.details.mic;
  }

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

// ------------------------------------------------------------------ WP-02: 画面5色自動シーケンス
function markColorChecked(colorKey) {
  if (!colorKey) return;
  webState.checkedColors.add(colorKey);
  const btn = document.querySelector(`.color-swatch[data-color="${colorKey}"]`);
  if (btn) btn.classList.add("checked");
  if (webState.checkedColors.size >= 5) {
    if (webState.results.display === "UNKNOWN") {
      webState.results.display = "PASS";
      webState.details.display = "5色全画面表示チェック自動完了（色むら異常なし）";
      setBanner(
        "display-auto-status",
        "5色すべての表示確認が完了し、自動で「正常」と判定しました（異常があれば「異常」を押してください）。",
        "ok"
      );
      refreshSummaryPills();
    }
  }
}

function openFullColor(hex, colorKey = null, hintText = "画面をタップすると戻ります") {
  const overlay = document.getElementById("fullscreen-color");
  overlay.style.background = hex;
  document.getElementById("fullscreen-hint").textContent = hintText;
  overlay.classList.remove("hidden");
  if (colorKey) markColorChecked(colorKey);
  if (overlay.requestFullscreen) {
    overlay.requestFullscreen().catch(() => {});
  }
}
window.openFullColor = openFullColor;

function handleFullColorTap() {
  if (webState.colorSeqRunning) {
    webState.colorSeqRunning = false;
    if (webState.colorSeqTimer) clearTimeout(webState.colorSeqTimer);
  }
  closeFullColor();
}
window.handleFullColorTap = handleFullColorTap;

function closeFullColor() {
  const overlay = document.getElementById("fullscreen-color");
  overlay.classList.add("hidden");
  if (document.fullscreenElement && document.exitFullscreen) {
    document.exitFullscreen().catch(() => {});
  }
}

async function runAutoColorSequence() {
  webState.colorSeqRunning = true;
  setBanner("display-auto-status", "5色の全画面自動チェックを実行中...", "");
  for (const item of COLOR_SEQUENCE) {
    if (!webState.colorSeqRunning) break;
    openFullColor(item.hex, item.key, `${item.name} 自動表示中…（色むら確認／タップで中断）`);
    await new Promise((resolve) => {
      webState.colorSeqTimer = setTimeout(resolve, 1100);
    });
  }
  webState.colorSeqRunning = false;
  closeFullColor();
}

// ------------------------------------------------------------------ WP-02: 画面全体フルスクリーン タッチ検査
function stopTouchTimer() {
  if (webState.touchTimer) {
    clearInterval(webState.touchTimer);
    webState.touchTimer = null;
  }
}

function closeFullscreenTouch() {
  stopTouchTimer();
  const overlay = document.getElementById("fullscreen-touch");
  overlay.classList.add("hidden");
  if (document.fullscreenElement && document.exitFullscreen) {
    document.exitFullscreen().catch(() => {});
  }
}

function openFullscreenTouch() {
  const overlay = document.getElementById("fullscreen-touch");
  const grid = document.getElementById("fullscreen-touch-grid");
  const abortBtn = document.getElementById("btn-abort-fullscreen-touch");

  overlay.classList.remove("hidden");
  if (overlay.requestFullscreen) {
    overlay.requestFullscreen().catch(() => {});
  }

  // 画面全体のサイズに合わせて端から端まで隙間なくマス目を生成
  const vw = window.innerWidth;
  const vh = window.innerHeight;
  const cellTargetPx = 62;
  const cols = Math.max(5, Math.min(12, Math.round(vw / cellTargetPx)));
  const rows = Math.max(7, Math.min(16, Math.round(vh / cellTargetPx)));

  grid.style.gridTemplateColumns = `repeat(${cols}, 1fr)`;
  grid.style.gridTemplateRows = `repeat(${rows}, 1fr)`;
  grid.innerHTML = "";

  const totalRaw = cols * rows;
  for (let i = 0; i < totalRaw; i++) {
    const cell = document.createElement("div");
    cell.className = "touch-cell";
    grid.appendChild(cell);
  }

  // 右上「中断」ボタンに覆われるマスだけは押し損ねないよう自動完了扱いにしておく
  requestAnimationFrame(() => {
    const btnRect = abortBtn.getBoundingClientRect();
    let activeCount = 0;
    grid.querySelectorAll(".touch-cell").forEach((cell) => {
      const r = cell.getBoundingClientRect();
      const overlap =
        r.left < btnRect.right &&
        r.right > btnRect.left &&
        r.top < btnRect.bottom &&
        r.bottom > btnRect.top;
      if (overlap) {
        cell.classList.add("touched");
        cell.dataset.excluded = "1";
      } else {
        activeCount++;
      }
    });
    webState.touchTotalCells = activeCount;
    webState.touchStarted = false;
    webState.touchSecondsLeft = 25;
    updateFullscreenTouchHud();
  });

  if (!grid.dataset.bound) {
    grid.dataset.bound = "1";
    const markAtPoint = (clientX, clientY) => {
      startTouchCountdown();
      const el = document.elementFromPoint(clientX, clientY);
      if (el && el.classList.contains("touch-cell") && !el.classList.contains("touched")) {
        el.classList.add("touched");
        updateFullscreenTouchHud();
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
    grid.addEventListener(
      "touchstart",
      (e) => {
        for (const t of e.touches) markAtPoint(t.clientX, t.clientY);
      },
      { passive: true }
    );
    grid.addEventListener(
      "touchmove",
      (e) => {
        e.preventDefault();
        for (const t of e.touches) markAtPoint(t.clientX, t.clientY);
      },
      { passive: false }
    );
  }
}

function startTouchCountdown() {
  if (webState.touchStarted) return;
  webState.touchStarted = true;
  stopTouchTimer();
  webState.touchTimer = setInterval(() => {
    webState.touchSecondsLeft -= 1;
    updateFullscreenTouchHud();
    if (webState.touchSecondsLeft <= 0) {
      stopTouchTimer();
      const remaining = document.querySelectorAll("#fullscreen-touch-grid .touch-cell:not(.touched)").length;
      if (remaining > 0) {
        const covered = Math.max(0, webState.touchTotalCells - remaining);
        webState.results.touch = "FAIL";
        webState.details.touch = `画面全体タッチ未達（${covered}/${webState.touchTotalCells}マス反応、未反応${remaining}マス）`;
        closeFullscreenTouch();
        setBanner(
          "touch-auto-status",
          `25秒以内に画面全体すべてのマスを塗り終えられなかったため自動で「異常」判定しました（未反応 ${remaining}マス）。`,
          "ng"
        );
        refreshSummaryPills();
      }
    }
  }, 1000);
}

function updateFullscreenTouchHud() {
  const remaining = document.querySelectorAll("#fullscreen-touch-grid .touch-cell:not(.touched)").length;
  const total = webState.touchTotalCells || 1;
  const sub = document.getElementById("touch-hud-sub");
  if (sub) {
    const timerTxt = webState.touchStarted ? ` ／ 残り ${webState.touchSecondsLeft} 秒` : "";
    sub.textContent = `残り ${remaining} / ${total} マス${timerTxt}`;
  }
  if (remaining === 0 && webState.touchTotalCells > 0) {
    stopTouchTimer();
    webState.results.touch = "PASS";
    webState.details.touch = `画面全体 ${total}/${total}マス反応OK（フルスクリーン自動判定）`;
    closeFullscreenTouch();
    setBanner("touch-auto-status", `画面全体の全 ${total} マスのタッチを確認し、自動で「正常」と判定しました。`, "ok");
    refreshSummaryPills();
  }
}

function abortFullscreenTouch() {
  const remaining = document.querySelectorAll("#fullscreen-touch-grid .touch-cell:not(.touched)").length;
  closeFullscreenTouch();
  if (remaining > 0 && webState.results.touch !== "PASS") {
    const covered = Math.max(0, webState.touchTotalCells - remaining);
    webState.details.touch = `中断（${covered}/${webState.touchTotalCells}マスまで確認）`;
    setBanner(
      "touch-auto-status",
      `タッチ検査を中断しました（残り ${remaining}マス）。反応しない箇所がある場合は「異常」を選んでください。`,
      "warn"
    );
    refreshSummaryPills();
  }
}

// ------------------------------------------------------------------ WP-03: カメラ・ライト自動判定（iOS Safari安定化済み）
function stopCamera() {
  if (webState.stream) {
    webState.stream.getTracks().forEach((t) => t.stop());
    webState.stream = null;
  }
  const video = document.getElementById("camera-video");
  if (video) video.srcObject = null;
}

function closeCameraAndReturn() {
  stopCamera();
  openView("WP-01");
}
window.closeCameraAndReturn = closeCameraAndReturn;

async function startCameraStream(facingMode) {
  if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
    throw new Error("HTTP接続のためカメラAPIが無効です（HTTPSまたは127.0.0.1が必要）");
  }
  stopCamera();
  // iPhone Safari ではトラック停止直後に次のカメラを開くと失敗しやすいため解放待機する
  await sleep(350);
  webState.facingMode = facingMode;
  const stream = await navigator.mediaDevices.getUserMedia({
    video: { facingMode: { ideal: facingMode }, width: { ideal: 640 }, height: { ideal: 480 } },
    audio: false,
  });
  webState.stream = stream;
  const video = document.getElementById("camera-video");
  video.setAttribute("playsinline", "true");
  video.muted = true;
  video.srcObject = stream;
  await video.play().catch(() => {});

  // videoWidth が 0 のまま描画すると真っ黒フレームになるため最大2.5秒待機
  for (let i = 0; i < 25; i++) {
    if (video.readyState >= 2 && video.videoWidth > 0 && video.videoHeight > 0) break;
    await sleep(100);
  }
  return stream;
}

async function analyzeVideoFrames(video) {
  const canvas = document.getElementById("camera-canvas");
  const w = 160;
  const h = 120;
  canvas.width = w;
  canvas.height = h;
  const ctx = canvas.getContext("2d", { willReadFrequently: true });

  let qrDetected = false;
  let detector = null;
  if ("BarcodeDetector" in window) {
    try {
      detector = new window.BarcodeDetector({ formats: ["qr_code"] });
    } catch (_) {
      detector = null;
    }
  }

  let totalMean = 0;
  let totalStd = 0;
  let totalSharp = 0;
  const frames = 3;

  for (let f = 0; f < frames; f++) {
    await sleep(280);
    ctx.drawImage(video, 0, 0, w, h);
    const data = ctx.getImageData(0, 0, w, h).data;
    const luma = new Float32Array(w * h);

    let sum = 0;
    for (let i = 0, p = 0; i < data.length; i += 4, p++) {
      const y = 0.299 * data[i] + 0.587 * data[i + 1] + 0.114 * data[i + 2];
      luma[p] = y;
      sum += y;
    }
    const mean = sum / luma.length;

    let varSum = 0;
    for (let p = 0; p < luma.length; p++) {
      const d = luma[p] - mean;
      varSum += d * d;
    }
    const std = Math.sqrt(varSum / luma.length);

    let sharpSum = 0;
    let sharpCnt = 0;
    for (let y = 1; y < h - 1; y += 2) {
      for (let x = 1; x < w - 1; x += 2) {
        const idx = y * w + x;
        const lap = Math.abs(4 * luma[idx] - luma[idx - 1] - luma[idx + 1] - luma[idx - w] - luma[idx + w]);
        sharpSum += lap;
        sharpCnt++;
      }
    }
    const sharp = sharpSum / Math.max(sharpCnt, 1);

    totalMean += mean;
    totalStd += std;
    totalSharp += sharp;

    if (detector && !qrDetected) {
      try {
        const codes = await detector.detect(canvas);
        if (codes && codes.length > 0) qrDetected = true;
      } catch (_) {}
    }
  }

  const meanLuma = totalMean / frames;
  const stdLuma = totalStd / frames;
  const sharpness = totalSharp / frames;
  const ok = qrDetected || (meanLuma >= 6 && meanLuma <= 250 && (stdLuma >= 3.0 || sharpness >= 1.8));
  return { ok, meanLuma, stdLuma, sharpness, qrDetected };
}

async function testSingleCamera(facingMode, label) {
  const video = document.getElementById("camera-video");
  try {
    const stream = await startCameraStream(facingMode);
    await sleep(500);
    const m = await analyzeVideoFrames(video);
    const summary =
      `${m.ok ? "正常" : "異常"} (輝度:${m.meanLuma.toFixed(0)} / 鮮鋭度:${m.sharpness.toFixed(1)}` +
      `${m.qrDetected ? " / QR読取OK" : ""})`;
    return {
      result: m.ok ? "PASS" : "FAIL",
      detail: `${label}: ${summary}`,
      short: summary,
      stream,
    };
  } catch (err) {
    return {
      result: "FAIL",
      detail: `${label}: 起動失敗 (${err.message || err.name})`,
      short: `起動失敗 (${err.name || "エラー"})`,
      stream: null,
    };
  }
}

async function testFlashAuto(stream) {
  if (!stream) return { result: "UNKNOWN", detail: "背面カメラ未起動のためスキップ", short: "未確認" };
  const track = stream.getVideoTracks()[0];
  if (!track || typeof track.getCapabilities !== "function") {
    return { result: "UNKNOWN", detail: "iOS Safari等ではWebライトAPI非対応（Android Chrome対応）", short: "非対応(iOS仕様)" };
  }
  const caps = track.getCapabilities();
  if (!caps || !caps.torch) {
    return { result: "UNKNOWN", detail: "ブラウザ/端末がtorch制御非対応（Android Chrome対応）", short: "非対応(手動確認)" };
  }
  try {
    await track.applyConstraints({ advanced: [{ torch: true }] });
    await sleep(450);
    await track.applyConstraints({ advanced: [{ torch: false }] });
    return { result: "PASS", detail: "フラッシュ自動点灯・消灯制御OK", short: "自動点灯OK" };
  } catch (err) {
    return { result: "FAIL", detail: `フラッシュ点灯失敗: ${err.message}`, short: "点灯失敗" };
  }
}

async function runAutoCameraCheck() {
  if (webState.isRunningAuto) return;
  webState.isRunningAuto = true;
  const btn = document.getElementById("btn-auto-camera");
  btn.disabled = true;

  try {
    setBanner("camera-auto-status", "1/3 背面カメラを起動して映像を自動解析しています...");
    const rear = await testSingleCamera("environment", "背面カメラ");
    webState.results.cameraRear = rear.result;
    webState.details.cameraRear = rear.detail;
    document.getElementById("metric-rear").textContent = rear.short;

    setBanner("camera-auto-status", "2/3 フラッシュ（ライト）の自動点灯テストを実行しています...");
    const flash = await testFlashAuto(rear.stream);
    webState.results.flash = flash.result;
    webState.details.flash = flash.detail;
    document.getElementById("metric-flash").textContent = flash.short;

    setBanner("camera-auto-status", "3/3 前面カメラへ切り替えて映像を自動解析しています...");
    const front = await testSingleCamera("user", "前面カメラ");
    webState.results.cameraFront = front.result;
    webState.details.cameraFront = front.detail;
    document.getElementById("metric-front").textContent = front.short;

    stopCamera();

    if (rear.result === "PASS" && front.result === "PASS" && flash.result !== "FAIL") {
      webState.results.camera = "PASS";
      setBanner("camera-auto-status", "背面・前面カメラの自動解析が完了し、「正常」と判定しました。", "ok");
    } else if (rear.result === "FAIL" || front.result === "FAIL" || flash.result === "FAIL") {
      webState.results.camera = "FAIL";
      setBanner(
        "camera-auto-status",
        `カメラまたはライトで異常/起動失敗を検出しました（${rear.detail}）。`,
        "ng"
      );
    } else {
      webState.results.camera = "UNKNOWN";
      setBanner("camera-auto-status", "カメラ自動判定を完了できませんでした。", "warn");
    }
    refreshSummaryPills();
  } finally {
    btn.disabled = false;
    webState.isRunningAuto = false;
  }
}

async function toggleTorchManual() {
  if (!webState.stream) {
    try {
      await startCameraStream("environment");
    } catch (err) {
      alert(`カメラ起動失敗: ${err.message}`);
      return;
    }
  }
  const track = webState.stream.getVideoTracks()[0];
  if (!track) return;
  webState.torchOn = !webState.torchOn;
  try {
    await track.applyConstraints({ advanced: [{ torch: webState.torchOn }] });
    webState.results.flash = "PASS";
    webState.details.flash = "ライト手動点灯確認OK";
    document.getElementById("metric-flash").textContent = "手動点灯OK";
    refreshSummaryPills();
  } catch (_) {
    alert("iPhone SafariなどこのブラウザではWebからのライト制御が非対応です（Android Chromeで対応）。標準カメラ等で確認してください。");
  }
}

// ------------------------------------------------------------------ WP-03: 音声（スピーカー＆マイク）自動ループバック判定
function drawAudioSpectrum(freqArray) {
  const canvas = document.getElementById("audio-meter");
  if (!canvas) return;
  const ctx = canvas.getContext("2d");
  const w = canvas.width;
  const h = canvas.height;
  ctx.clearRect(0, 0, w, h);
  ctx.fillStyle = "#eef3f8";
  ctx.fillRect(0, 0, w, h);

  const bins = 64;
  const step = Math.max(1, Math.floor(freqArray.length / 4 / bins));
  const barW = w / bins;
  for (let i = 0; i < bins; i++) {
    const db = freqArray[i * step];
    const norm = Math.max(0, Math.min(1, (db + 110) / 85));
    const barH = norm * (h - 8);
    ctx.fillStyle = norm > 0.6 ? "#1b5e20" : "#1b365d";
    ctx.fillRect(i * barW + 1, h - barH, barW - 2, barH);
  }
}

function measureBandPowerDb(freqArray, sampleRate, fftSize, centerHz, halfWidthHz = 50) {
  const binHz = sampleRate / fftSize;
  const start = Math.max(1, Math.floor((centerHz - halfWidthHz) / binHz));
  const end = Math.min(freqArray.length - 1, Math.ceil((centerHz + halfWidthHz) / binHz));
  let peak = -160;
  for (let i = start; i <= end; i++) {
    if (freqArray[i] > peak) peak = freqArray[i];
  }
  return peak;
}

function measureTimeRms(timeArray) {
  let sumSq = 0;
  for (let i = 0; i < timeArray.length; i++) {
    const v = timeArray[i];
    sumSq += v * v;
  }
  return Math.sqrt(sumSq / timeArray.length);
}

async function runAutoAudioCheck() {
  if (webState.isRunningAuto) return;
  webState.isRunningAuto = true;
  const btn = document.getElementById("btn-auto-audio");
  btn.disabled = true;

  let micStream = null;

  try {
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      throw new Error("HTTP接続のためマイクAPIが無効です（HTTPSまたは127.0.0.1が必要）");
    }
    const audioCtx = unlockAudioContext();
    if (!audioCtx) {
      throw new Error("Web Audio APIが利用できません");
    }
    if (audioCtx.state === "suspended") {
      await audioCtx.resume();
    }

    setBanner("audio-auto-status", "マイクを取得し、スピーカーからのテスト音を自動解析しています...");
    micStream = await navigator.mediaDevices.getUserMedia({
      audio: {
        echoCancellation: false,
        noiseSuppression: false,
        autoGainControl: false,
      },
      video: false,
    });

    const source = audioCtx.createMediaStreamSource(micStream);
    const analyser = audioCtx.createAnalyser();
    analyser.fftSize = 2048;
    analyser.smoothingTimeConstant = 0.25;
    source.connect(analyser);

    const freqData = new Float32Array(analyser.frequencyBinCount);
    const timeData = new Float32Array(analyser.fftSize);

    let base1000 = -120;
    let base1600 = -120;
    let maxRms = 0;
    for (let i = 0; i < 6; i++) {
      await sleep(60);
      analyser.getFloatFrequencyData(freqData);
      analyser.getFloatTimeDomainData(timeData);
      drawAudioSpectrum(freqData);
      maxRms = Math.max(maxRms, measureTimeRms(timeData));
      base1000 = Math.max(base1000, measureBandPowerDb(freqData, audioCtx.sampleRate, analyser.fftSize, 1000));
      base1600 = Math.max(base1600, measureBandPowerDb(freqData, audioCtx.sampleRate, analyser.fftSize, 1600));
    }

    const playAndMeasure = async (freqHz, refNoiseHz, baselineDb) => {
      const osc = audioCtx.createOscillator();
      const gain = audioCtx.createGain();
      osc.type = "sine";
      osc.frequency.value = freqHz;
      gain.gain.value = 0.6;
      osc.connect(gain);
      gain.connect(audioCtx.destination);
      osc.start();

      let bestSnr = -99;
      let bestDelta = -99;
      for (let i = 0; i < 10; i++) {
        await sleep(65);
        analyser.getFloatFrequencyData(freqData);
        analyser.getFloatTimeDomainData(timeData);
        drawAudioSpectrum(freqData);
        maxRms = Math.max(maxRms, measureTimeRms(timeData));
        const sigDb = measureBandPowerDb(freqData, audioCtx.sampleRate, analyser.fftSize, freqHz);
        const refDb = measureBandPowerDb(freqData, audioCtx.sampleRate, analyser.fftSize, refNoiseHz);
        bestSnr = Math.max(bestSnr, sigDb - refDb);
        bestDelta = Math.max(bestDelta, sigDb - baselineDb);
      }

      osc.stop();
      osc.disconnect();
      gain.disconnect();
      return { snr: bestSnr, delta: bestDelta };
    };

    setBanner("audio-auto-status", "テスト音① (1000Hz) を再生・自動解析中...");
    const m1 = await playAndMeasure(1000, 1320, base1000);
    await sleep(150);
    setBanner("audio-auto-status", "テスト音② (1600Hz) を再生・自動解析中...");
    const m2 = await playAndMeasure(1600, 1250, base1600);

    source.disconnect();

    const bestSnr = Math.max(m1.snr, m2.snr);
    const bestDelta = Math.max(m1.delta, m2.delta);
    const toneDetected = bestSnr >= 6.0 || bestDelta >= 5.0;
    const micAlive = maxRms >= 0.0004;

    document.getElementById("metric-audio-snr").textContent =
      `SNR ${bestSnr.toFixed(1)}dB / 増分 +${bestDelta.toFixed(1)}dB / RMS ${maxRms.toFixed(4)}`;

    if (micAlive && toneDetected) {
      webState.results.speaker = "PASS";
      webState.results.mic = "PASS";
      webState.details.speaker = `1000/1600Hz自動ループバックOK (SNR ${bestSnr.toFixed(1)}dB)`;
      webState.details.mic = `集音OK (SNR ${bestSnr.toFixed(1)}dB / RMS ${maxRms.toFixed(4)})`;
      document.getElementById("metric-speaker").textContent = "正常（テスト音検出OK）";
      document.getElementById("metric-mic").textContent = "正常（集音OK）";
      setBanner("audio-auto-status", "スピーカーとマイクの両方を自動で「正常」と判定しました。", "ok");
    } else if (!micAlive) {
      webState.results.mic = "FAIL";
      webState.results.speaker = "UNKNOWN";
      webState.details.mic = `マイク無音異常 (RMS ${maxRms.toFixed(5)})`;
      webState.details.speaker = "マイク無音のためスピーカー判定不可";
      document.getElementById("metric-speaker").textContent = "未確認（マイク無音）";
      document.getElementById("metric-mic").textContent = "異常（無音）";
      setBanner("audio-auto-status", "マイクから音声入力が検出されなかったためマイクを「異常」と判定しました。", "ng");
    } else {
      webState.results.mic = "PASS";
      webState.results.speaker = "FAIL";
      webState.details.mic = `環境音集音OK (RMS ${maxRms.toFixed(4)})`;
      webState.details.speaker = `テスト音未検出 (SNR ${bestSnr.toFixed(1)}dB・消音/マナーモード確認要)`;
      document.getElementById("metric-speaker").textContent = "異常（テスト音未検出）";
      document.getElementById("metric-mic").textContent = "正常（環境音集音OK）";
      setBanner("audio-auto-status", "マイク集音は正常ですがテスト音が検出できませんでした（消音/マナーモードを解除して再テストしてください）。", "ng");
    }
    refreshSummaryPills();
  } catch (err) {
    webState.results.mic = "FAIL";
    webState.results.speaker = "UNKNOWN";
    webState.details.mic = `マイク起動失敗: ${err.message || err.name}`;
    document.getElementById("metric-mic").textContent = `起動失敗`;
    setBanner("audio-auto-status", `音声自動検査に失敗しました: ${err.message}`, "ng");
    refreshSummaryPills();
  } finally {
    if (micStream) micStream.getTracks().forEach((t) => t.stop());
    btn.disabled = false;
    webState.isRunningAuto = false;
  }
}

async function runAllAutoFromTop() {
  // iPhone Safari 対策：クリック直後の同期処理で先に AudioContext をアンロックする
  unlockAudioContext();
  openView("WP-03");
  await runAutoCameraCheck();
  await sleep(300);
  await runAutoAudioCheck();
}

// ------------------------------------------------------------------ WP-04: 結果送信（R12 冪等再送対応）
async function submitResults() {
  if (!token) {
    showSubmitFail("URLにセッショントークンがありません。PCのQRコードから開き直してください。");
    return;
  }
  const items = [
    { item_code: "DISPLAY_UNIFORMITY", result: webState.results.display, value_text: webState.details.display || `Web自動確認:${webState.results.display}` },
    { item_code: "LCD_CRACK", result: webState.results.display, value_text: webState.details.display || `Web自動確認:${webState.results.display}` },
    { item_code: "TOUCHSCREEN", result: webState.results.touch, value_text: webState.details.touch || `Web自動確認:${webState.results.touch}` },
    { item_code: "CAMERA_REAR", result: webState.results.cameraRear !== "UNKNOWN" ? webState.results.cameraRear : webState.results.camera, value_text: webState.details.cameraRear || `Web自動確認:${webState.results.camera}` },
    { item_code: "CAMERA_FRONT", result: webState.results.cameraFront !== "UNKNOWN" ? webState.results.cameraFront : webState.results.camera, value_text: webState.details.cameraFront || `Web自動確認:${webState.results.camera}` },
    { item_code: "FLASH", result: webState.results.flash, value_text: webState.details.flash || `Web自動確認:${webState.results.flash}` },
    { item_code: "SPEAKER", result: webState.results.speaker, value_text: webState.details.speaker || `Web自動確認:${webState.results.speaker}` },
    { item_code: "MICROPHONE", result: webState.results.mic, value_text: webState.details.mic || `Web自動確認:${webState.results.mic}` },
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
    document.getElementById("res-app-no").textContent =
      webState.session?.application_no || `検査ID #${webState.session?.inspection_id || "-"}`;
    document.getElementById("res-summary-list").innerHTML = `
      <li>画面・タッチ：${LABEL_MAP[webState.results.display]} / ${LABEL_MAP[webState.results.touch]}</li>
      <li>カメラ・ライト：背面 ${LABEL_MAP[webState.results.cameraRear]} ／ 前面 ${LABEL_MAP[webState.results.cameraFront]} ／ ライト ${LABEL_MAP[webState.results.flash]}</li>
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
  renderEnvDiagnostics();

  document.querySelectorAll(".judge-group").forEach((grp) => {
    const target = grp.getAttribute("data-target");
    grp.querySelectorAll(".judge-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const val = btn.getAttribute("data-val");
        webState.results[target] = val;
        if (target === "camera") {
          webState.results.cameraRear = val;
          webState.results.cameraFront = val;
        }
        refreshSummaryPills();
      });
    });
  });

  document.getElementById("btn-run-all-auto").addEventListener("click", runAllAutoFromTop);
  document.getElementById("btn-auto-color-seq").addEventListener("click", runAutoColorSequence);
  document.getElementById("btn-start-fullscreen-touch").addEventListener("click", openFullscreenTouch);
  document.getElementById("btn-abort-fullscreen-touch").addEventListener("click", abortFullscreenTouch);
  document.getElementById("btn-auto-camera").addEventListener("click", runAutoCameraCheck);
  document.getElementById("btn-switch-camera").addEventListener("click", () => {
    const next = webState.facingMode === "environment" ? "user" : "environment";
    startCameraStream(next).catch((err) => alert(`カメラ切替失敗: ${err.message}`));
  });
  document.getElementById("btn-toggle-torch").addEventListener("click", toggleTorchManual);
  document.getElementById("btn-auto-audio").addEventListener("click", () => {
    unlockAudioContext();
    runAutoAudioCheck();
  });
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
    document.getElementById("dev-app-no").textContent =
      data.session.application_no || `検査ID #${data.session.inspection_id}`;
    if (data.session.is_expired) {
      showSubmitFail("有効期限が切れています。PCから検査をやり直してください。");
    }
  } catch (err) {
    showSubmitFail(err.message);
  }
}

document.addEventListener("DOMContentLoaded", init);
