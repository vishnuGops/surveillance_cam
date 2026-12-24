(() => {
  const RECORDINGS_PAGE_SIZE = 25;

  // ---------------- STATE ----------------
  const state = {
    activeTab: "cameras", // "cameras" | "recordings"
    layout: "grid",       // "grid" | "focus"
    focusedCameraId: null,
    cameras: [],
    storage: null,
    settings: null,
    recordings: [],
    dates: [],
    recordingCameras: [],
    selectedClipId: null,
    selectedClip: null,
    pagination: {
      page: 1,
      pageSize: RECORDINGS_PAGE_SIZE,
      totalCount: 0,
      totalPages: 1,
      totalBytes: 0,
      hasPrev: false,
      hasNext: false,
    },
    checkedClipIds: new Set(),
    lastCheckedIndex: null,
    filters: {
      cameraId: "",
      date: "",
      starredOnly: false,
      motionOnly: false,
    },
    playbackSpeed: 1,
    renamingCameraId: null,
    lastPickerSig: "",
    lastCameraFilterSig: "",
    cameraOnlineState: new Map(),
    streamReconnectTimers: new Map(),
    streamBackoffMs: new Map(),
    pendingSettings: new Map(), // "cam-0:record_mode" -> the press being saved
    recordingsReqSeq: 0,
    isPaging: false,
  };

  // ---------------- DOM ----------------
  const systemSummary = document.getElementById("system-summary");
  const tabCameras = document.getElementById("tab-cameras");
  const tabRecordings = document.getElementById("tab-recordings");
  const panelCameras = document.getElementById("panel-cameras");
  const panelRecordings = document.getElementById("panel-recordings");
  const badgeCameras = document.getElementById("badge-cameras");
  const badgeRecordings = document.getElementById("badge-recordings");

  const storagePillBtn = document.getElementById("btn-storage-settings");
  const storagePillMeta = document.getElementById("storage-pill-meta");
  const storageBarFill = document.getElementById("storage-bar-fill");
  const btnScanCameras = document.getElementById("btn-scan-cameras");

  const cameraWall = document.getElementById("camera-wall");
  const focusBar = document.getElementById("focus-bar");
  const layoutChoice = document.getElementById("layout-choice");
  const btnLayoutGrid = document.getElementById("btn-layout-grid");
  const btnLayoutFocus = document.getElementById("btn-layout-focus");

  const recordingPlayer = document.getElementById("recording-player");
  const videoCenterOverlay = document.getElementById("video-center-overlay");
  const btnCenterAction = document.getElementById("btn-center-action");
  const centerBufferRing = document.getElementById("center-buffer-ring");
  const player = document.getElementById("player");
  const theaterPlaceholder = document.getElementById("theater-placeholder");
  const theaterBar = document.getElementById("theater-bar");
  const playerClipTitle = document.getElementById("player-clip-title");
  const playerClipMeta = document.getElementById("player-clip-meta");
  const playerClipTime = document.getElementById("player-clip-time");
  const playerMotion = document.getElementById("player-motion");
  const playerMotionTrack = document.getElementById("player-motion-track");
  const playerMotionEvents = document.getElementById("player-motion-events");
  const btnPrevClip = document.getElementById("btn-prev-clip");
  const btnNextClip = document.getElementById("btn-next-clip");
  const btnToggleStar = document.getElementById("btn-toggle-star");
  const starLabel = document.getElementById("star-label");
  const btnDownloadClip = document.getElementById("btn-download-clip");
  const btnDeleteClip = document.getElementById("btn-delete-clip");
  const speedButtons = Array.from(document.querySelectorAll("[data-speed]"));

  const filterCamera = document.getElementById("filter-camera");
  const filterDate = document.getElementById("filter-date");
  const btnFilterStarred = document.getElementById("btn-filter-starred");
  const btnFilterMotion = document.getElementById("btn-filter-motion");
  const btnRefreshRecordings = document.getElementById("btn-refresh-recordings");
  const checkboxSelectAll = document.getElementById("checkbox-select-all");
  const clipSelectedLabel = document.getElementById("clip-selected-label");
  const btnDeleteSelected = document.getElementById("btn-delete-selected");
  const clipCountLabel = document.getElementById("clip-count-label");
  const library = document.getElementById("library");
  const clipList = document.getElementById("clip-list");
  const recordingsEmpty = document.getElementById("recordings-empty");
  const clipPagination = document.getElementById("clip-pagination");
  const btnPagePrev = document.getElementById("btn-page-prev");
  const btnPageNext = document.getElementById("btn-page-next");
  const clipPageLabel = document.getElementById("clip-page-label");

  const dialogStorage = document.getElementById("dialog-storage");
  const btnCloseStorage = document.getElementById("btn-close-storage");
  const btnCancelStorage = document.getElementById("btn-cancel-storage");
  const btnRunCleanup = document.getElementById("btn-run-cleanup");
  const formStorage = document.getElementById("form-storage-settings");
  const modalStoragePath = document.getElementById("modal-storage-path");
  const modalRecUsed = document.getElementById("modal-rec-used");
  const modalRecCount = document.getElementById("modal-rec-count");
  const modalDiskFree = document.getElementById("modal-disk-free");
  const modalRecCap = document.getElementById("modal-rec-cap");
  const modalRecKept = document.getElementById("modal-rec-kept");
  const modalGauge = document.getElementById("modal-gauge");
  const inputMaxGb = document.getElementById("input-max-gb");
  const inputMaxDays = document.getElementById("input-max-days");
  const inputSegMinutes = document.getElementById("input-seg-minutes");
  const inputAutoRecord = document.getElementById("input-auto-record");

  const dialogRename = document.getElementById("dialog-rename");
  const btnCloseRename = document.getElementById("btn-close-rename");
  const btnCancelRename = document.getElementById("btn-cancel-rename");
  const formRename = document.getElementById("form-rename");
  const inputCameraName = document.getElementById("input-camera-name");

  const dialogConfirm = document.getElementById("dialog-confirm");
  const confirmTitle = document.getElementById("dialog-confirm-title");
  const confirmText = document.getElementById("dialog-confirm-text");

  const storageNote = document.getElementById("storage-note");
  const btnTheme = document.getElementById("btn-theme");
  const toastEl = document.getElementById("toast");
  let toastTimer = null;

  // ---------------- HELPERS ----------------
  function showToast(message) {
    // Hidden and shown again, so it lands above a dialog opened since.
    if (toastEl.matches(":popover-open")) toastEl.hidePopover();
    toastEl.showPopover();
    toastEl.textContent = message;
    window.clearTimeout(toastTimer);
    toastTimer = window.setTimeout(() => toastEl.hidePopover(), 3200);
  }

  // Screen readers announce a live region again on every write, so write only what changed.
  function setText(el, text) {
    if (el.textContent !== text) el.textContent = text;
  }

  function icon(name, className = "") {
    return `<svg class="icon ${className}" aria-hidden="true"><use href="#i-${name}" /></svg>`;
  }

  function plural(count, word) {
    return `${count} ${word}${count === 1 ? "" : "s"}`;
  }

  // Resolves to true only when the delete button was pressed.
  function confirmDelete(title, text) {
    confirmTitle.textContent = title;
    confirmText.textContent = text;
    dialogConfirm.returnValue = "";
    dialogConfirm.showModal();
    return new Promise((resolve) => {
      dialogConfirm.addEventListener(
        "close",
        () => resolve(dialogConfirm.returnValue === "yes"),
        { once: true }
      );
    });
  }

  function formatGb(bytes) {
    return (Number(bytes || 0) / 1024 ** 3).toFixed(1);
  }

  function formatBytes(bytes) {
    const val = Number(bytes || 0);
    if (val >= 1024 ** 3) return `${formatGb(val)} GB`;
    if (val >= 1024 ** 2) return `${(val / 1024 ** 2).toFixed(1)} MB`;
    if (val >= 1024) return `${(val / 1024).toFixed(0)} KB`;
    return `${val} B`;
  }

  function formatDuration(seconds) {
    const total = Math.max(0, Math.round(Number(seconds || 0)));
    return `${Math.floor(total / 60)}:${String(total % 60).padStart(2, "0")}`;
  }

  // "Today, 8:02:00 AM", "Yesterday, …", or the date.
  function formatClipDateTime(isoString, { seconds = true } = {}) {
    if (!isoString) return "--";
    const dt = new Date(isoString);
    if (Number.isNaN(dt.getTime())) return isoString;
    const time = dt.toLocaleTimeString([], {
      hour: "numeric",
      minute: "2-digit",
      second: seconds ? "2-digit" : undefined,
    });
    const day = new Date();
    if (dt.toDateString() === day.toDateString()) return `Today, ${time}`;
    day.setDate(day.getDate() - 1);
    if (dt.toDateString() === day.toDateString()) return `Yesterday, ${time}`;
    return `${formatDate(dt)}, ${time}`;
  }

  function formatDate(dt) {
    return dt.toLocaleDateString([], { year: "numeric", month: "short", day: "numeric" });
  }

  async function apiJson(url, options = {}) {
    const response = await fetch(url, {
      cache: "no-store",
      ...options,
      headers: {
        "Content-Type": "application/json",
        ...(options.headers || {}),
      },
    });
    if (!response.ok) {
      let detail = `Request failed (${response.status})`;
      try {
        const body = await response.json();
        if (body.detail) detail = body.detail;
      } catch {
        // ignore
      }
      throw new Error(detail);
    }
    return response.json();
  }

  // ---------------- THEME ----------------
  // Follows the system until pinned here; the script in <head> applies a pinned one.
  const systemDark = window.matchMedia("(prefers-color-scheme: dark)");

  function syncTheme() {
    const pinned = document.documentElement.dataset.theme;
    const dark = pinned ? pinned === "dark" : systemDark.matches;
    btnTheme.classList.toggle("is-dark", dark);
    btnTheme.setAttribute("aria-label", dark ? "Use the light theme" : "Use the dark theme");
  }

  btnTheme.addEventListener("click", () => {
    const next = btnTheme.classList.contains("is-dark") ? "light" : "dark";
    document.documentElement.dataset.theme = next;
    try {
      localStorage.setItem("theme", next);
    } catch {
      // storage blocked: it lasts until the page closes
    }
    syncTheme();
  });
  systemDark.addEventListener("change", syncTheme);
  syncTheme();

  // ---------------- TAB NAVIGATION ----------------
  function setActiveTab(tab) {
    state.activeTab = tab;
    const isCameras = tab === "cameras";

    [
      [tabCameras, panelCameras, isCameras],
      [tabRecordings, panelRecordings, !isCameras],
    ].forEach(([button, panel, active]) => {
      button.setAttribute("aria-selected", String(active));
      button.tabIndex = active ? 0 : -1;
      panel.hidden = !active;
    });

    syncStreamSources();
    if (!isCameras) {
      fetchRecordings();
    }
  }

  [tabCameras, tabRecordings].forEach((button) => {
    button.addEventListener("click", () => {
      setActiveTab(button === tabCameras ? "cameras" : "recordings");
      window.scrollTo(0, 0);
    });
    button.addEventListener("keydown", (e) => {
      if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
      const other = button === tabCameras ? tabRecordings : tabCameras;
      other.focus();
      other.click();
    });
  });

  function clearStreamReconnect(camId) {
    const timer = state.streamReconnectTimers.get(camId);
    if (timer) {
      window.clearTimeout(timer);
      state.streamReconnectTimers.delete(camId);
    }
  }

  function shouldCameraStream(camId) {
    if (document.hidden) return false;
    if (state.activeTab !== "cameras") return false;
    if (state.layout === "focus" && state.focusedCameraId !== camId) return false;
    return true;
  }

  function startStreamImg(img, camId, { forceReload = false } = {}) {
    clearStreamReconnect(camId);
    if (!forceReload && img.dataset.streaming === "1") return;
    img.dataset.streaming = "1";
    img.src = `/api/cameras/${encodeURIComponent(camId)}/stream?t=${Date.now()}`;
  }

  function stopStreamImg(img, camId) {
    clearStreamReconnect(camId);
    state.streamBackoffMs.delete(camId);
    if (img.dataset.streaming) {
      img.removeAttribute("src");
      delete img.dataset.streaming;
    }
  }

  function scheduleStreamReconnect(img, camId) {
    if (!shouldCameraStream(camId)) return;
    if (state.streamReconnectTimers.has(camId)) return;
    const prev = state.streamBackoffMs.get(camId) || 1500;
    const delay = Math.min(5000, prev);
    state.streamBackoffMs.set(camId, Math.min(5000, Math.round(delay * 1.6)));
    const timer = window.setTimeout(() => {
      state.streamReconnectTimers.delete(camId);
      if (!img.isConnected || !shouldCameraStream(camId)) return;
      startStreamImg(img, camId, { forceReload: true });
    }, delay);
    state.streamReconnectTimers.set(camId, timer);
  }

  function syncStreamSources() {
    const cards = cameraWall.querySelectorAll(".cam");
    cards.forEach((card) => {
      const camId = card.dataset.camId;
      const img = card.querySelector("img");
      if (!img) return;

      if (shouldCameraStream(camId)) {
        startStreamImg(img, camId);
      } else {
        stopStreamImg(img, camId);
      }
    });
  }

  // ---------------- LAYOUT MODE (GRID <-> FOCUS) ----------------
  function setLayout(mode, focusId = null) {
    state.layout = mode;
    if (focusId) {
      state.focusedCameraId = focusId;
    }
    syncLayout();
    syncStreamSources();
  }

  function syncLayout() {
    const hasCameras = state.cameras.length > 0;
    // The focused camera can be gone after a scan: fall back to the first.
    if (!state.cameras.some((c) => c.id === state.focusedCameraId)) {
      state.focusedCameraId = hasCameras ? state.cameras[0].id : null;
    }

    layoutChoice.hidden = !hasCameras;
    cameraWall.dataset.layout = hasCameras ? state.layout : "grid";
    btnLayoutGrid.setAttribute("aria-pressed", String(state.layout === "grid"));
    btnLayoutFocus.setAttribute("aria-pressed", String(state.layout === "focus"));

    cameraWall.querySelectorAll(".cam").forEach((card) => {
      card.classList.toggle("is-focused", card.dataset.camId === state.focusedCameraId);
    });
    renderPicker();
  }

  function renderPicker() {
    focusBar.hidden = state.layout !== "focus" || state.cameras.length < 2;

    const sig = JSON.stringify(state.cameras.map((c) => [c.id, c.name]));
    if (sig !== state.lastPickerSig) {
      state.lastPickerSig = sig;
      focusBar.replaceChildren(
        ...state.cameras.map((cam) => {
          const btn = document.createElement("button");
          btn.type = "button";
          btn.className = "btn";
          btn.dataset.camId = cam.id;
          btn.textContent = cam.name;
          btn.addEventListener("click", () => setLayout("focus", cam.id));
          return btn;
        })
      );
    }
    focusBar.querySelectorAll("button").forEach((btn) => {
      btn.setAttribute("aria-pressed", String(btn.dataset.camId === state.focusedCameraId));
    });
  }

  btnLayoutGrid.addEventListener("click", () => setLayout("grid"));
  btnLayoutFocus.addEventListener("click", () => setLayout("focus"));

  // ---------------- CAMERA WALL RENDERING ----------------
  // The API field each switch saves, its options, and what the notice says once saved.
  const SETTINGS = [
    {
      key: "record_mode",
      label: "Record",
      options: [["always", "Always"], ["motion", "Motion"], ["off", "Off"]],
      read: (cam) =>
        cam.recording?.mode ||
        cam.record_mode ||
        (cam.recording?.enabled ? "always" : "off"),
      saved: {
        always: "records all the time",
        motion: "records when something moves",
        off: "stopped recording",
      },
    },
    {
      key: "motion_sensitivity",
      label: "Sensitivity",
      options: [["off", "Off"], ["low", "Low"], ["medium", "Med"], ["high", "High"]],
      read: (cam) => (cam.motion?.sensitivity || "medium").toLowerCase(),
      saved: {
        off: "no longer looks for motion",
        low: "motion sensitivity is low",
        medium: "motion sensitivity is medium",
        high: "motion sensitivity is high",
      },
    },
    {
      key: "night_mode",
      label: "Night vision",
      options: [["auto", "Auto"], ["on", "On"], ["off", "Off"]],
      read: (cam) => cam.night_vision?.mode || "auto",
      saved: {
        auto: "night vision is automatic",
        on: "night vision is on",
        off: "night vision is off",
      },
    },
  ];

  const settingQueues = new Map();

  // The switch moves at once; polls leave it alone until the server has the new value.
  // Each switch saves one press at a time, so the last press is also the last to be saved.
  function saveSetting(camId, setting, value) {
    const key = `${camId}:${setting.key}`;
    const press = { value };
    state.pendingSettings.set(key, press);
    renderCameras();
    const save = async () => {
      try {
        await apiJson(`/api/cameras/${encodeURIComponent(camId)}`, {
          method: "PATCH",
          body: JSON.stringify({ [setting.key]: value }),
          signal: AbortSignal.timeout(15000),
        });
        // Pressed again since: that one refreshes and reports.
        if (state.pendingSettings.get(key) !== press) return;
        const cam = state.cameras.find((c) => c.id === camId);
        showToast(`${cam ? cam.name : camId}: ${setting.saved[value]}`);
        await refreshCameras();
      } catch (err) {
        showToast(err.name === "TimeoutError" ? "EYEz didn't answer. Try again." : err.message);
      } finally {
        if (state.pendingSettings.get(key) === press) {
          state.pendingSettings.delete(key);
          renderCameras();
        }
      }
    };
    settingQueues.set(key, (settingQueues.get(key) || Promise.resolve()).then(save, save));
  }

  function createCameraCard(cam) {
    const card = document.createElement("article");
    card.className = "cam slab";
    card.dataset.camId = cam.id;

    card.innerHTML = `
      <div class="screen">
        <img alt="" width="1280" height="720" decoding="async" />
        <div class="screen-message" data-field="offline" hidden>
          <strong>No signal</strong>
          <span data-field="error"></span>
        </div>
        <div class="labels">
          <span class="label" data-field="recording" hidden>
            <span class="dot" aria-hidden="true"></span><span data-field="recording-text"></span>
          </span>
          <span class="label label-motion" data-field="motion" hidden>${icon("motion")}Motion</span>
          <span class="label" data-field="night" hidden>${icon("night")}Night vision</span>
          <span class="label label-video" data-field="video"></span>
        </div>
        <div class="loop" data-field="loop" aria-hidden="true" hidden><span></span></div>
        <button type="button" class="cam-open" data-action="focus"></button>
      </div>
      <div class="cam-info">
        <div class="title-row">
          <div>
            <h2 data-field="name"></h2>
            <p class="muted"><span class="usb" data-field="usb"></span><span data-field="counts"></span></p>
          </div>
          <div class="keys">
            <button type="button" class="key" data-action="snapshot" aria-label="Take a snapshot" title="Take a snapshot">${icon("snapshot")}</button>
            <button type="button" class="key" data-action="rename" aria-label="Rename" title="Rename">${icon("rename")}</button>
            <button type="button" class="key" data-action="fullscreen" aria-label="Full screen" title="Full screen">${icon("full")}</button>
          </div>
        </div>
        <div class="settings">
          ${SETTINGS.map(
            (setting) => `
              <div class="setting">
                <span aria-hidden="true">${setting.label}</span>
                <div class="choice" role="group" aria-label="${setting.label}">
                  ${setting.options
                    .map(
                      ([value, text]) =>
                        `<button type="button" data-setting="${setting.key}" data-value="${value}">${text}</button>`
                    )
                    .join("")}
                </div>
              </div>`
          ).join("")}
        </div>
      </div>
    `;

    const streamImg = card.querySelector("img");
    streamImg.addEventListener("load", () => {
      state.streamBackoffMs.delete(cam.id);
      clearStreamReconnect(cam.id);
    });
    streamImg.addEventListener("error", () => {
      if (streamImg.dataset.streaming === "1") {
        scheduleStreamReconnect(streamImg, cam.id);
      }
    });

    card.querySelector('[data-action="focus"]').addEventListener("click", () => {
      setLayout("focus", cam.id);
      // The button just pressed is gone in Focus: carry the keyboard to what replaced it.
      btnLayoutFocus.focus({ preventScroll: true });
    });

    // The name opens it too, for the mouse; the picture is the button.
    card.querySelector('[data-field="name"]').addEventListener("click", () => {
      if (state.layout === "grid") setLayout("focus", cam.id);
    });

    card.querySelectorAll("[data-setting]").forEach((btn) => {
      btn.addEventListener("click", () => {
        if (btn.getAttribute("aria-pressed") === "true") return;
        const setting = SETTINGS.find((s) => s.key === btn.dataset.setting);
        saveSetting(cam.id, setting, btn.dataset.value);
      });
    });

    card.querySelector('[data-action="snapshot"]').addEventListener("click", async () => {
      const current = state.cameras.find((c) => c.id === cam.id);
      try {
        const resp = await fetch(
          `/api/cameras/${encodeURIComponent(cam.id)}/snapshot?save=1&t=${Date.now()}`,
          { cache: "no-store" }
        );
        if (!resp.ok) throw new Error("The snapshot isn't ready yet. Try again.");
        const blob = await resp.blob();
        const url = URL.createObjectURL(blob);
        const a = document.createElement("a");
        const stamp = new Date().toISOString().replace(/[:.]/g, "-");
        a.href = url;
        a.download = `EYEz_${cam.id}_${stamp}.jpg`;
        document.body.appendChild(a);
        a.click();
        a.remove();
        URL.revokeObjectURL(url);
        showToast(`Snapshot of ${current ? current.name : cam.id} saved`);
      } catch (err) {
        showToast(err.message || "Couldn't take a snapshot");
      }
    });

    card.querySelector('[data-action="rename"]').addEventListener("click", () => {
      const current = state.cameras.find((c) => c.id === cam.id);
      state.renamingCameraId = cam.id;
      inputCameraName.value = current ? current.name : cam.name;
      dialogRename.showModal();
      inputCameraName.select();
    });

    card.querySelector('[data-action="fullscreen"]').addEventListener("click", async () => {
      const stage = card.querySelector(".screen");
      try {
        if (document.fullscreenElement) {
          await document.exitFullscreen();
        } else {
          await stage.requestFullscreen();
        }
      } catch {
        // ignore browser policy errors
      }
    });

    return card;
  }

  function updateCameraCard(card, cam) {
    const field = (name) => card.querySelector(`[data-field="${name}"]`);
    const img = card.querySelector("img");
    const isOnline = Boolean(cam.online);

    setText(field("name"), cam.name);
    setText(field("usb"), `USB ${cam.index}, `);
    setText(
      field("counts"),
      `${cam.active_viewers} watching, ${plural(cam.recording.segments_completed, "clip")}`
    );
    img.alt = `Live picture from ${cam.name}`;
    card.querySelector('[data-action="focus"]').setAttribute("aria-label", `Show only ${cam.name}`);

    const { width, height } = cam.resolution || {};
    const fps = `${Math.round(Number(cam.fps || 0))} fps`;
    field("video").hidden = !isOnline;
    setText(field("video"), width && height ? `${width}×${height}, ${fps}` : fps);

    const wasOnline = state.cameraOnlineState.get(cam.id);
    state.cameraOnlineState.set(cam.id, isOnline);
    field("offline").hidden = isOnline;
    if (!isOnline) {
      setText(field("error"), cam.error || "Trying to reconnect");
    } else if (wasOnline === false && shouldCameraStream(cam.id)) {
      state.streamBackoffMs.delete(cam.id);
      startStreamImg(img, cam.id, { forceReload: true });
    }

    const mode = SETTINGS[0].read(cam);
    const isRecording = Boolean(cam.recording?.active);
    const isWaiting = !isRecording && Boolean(cam.recording?.standby) && isOnline;
    const length = Math.max(1, cam.recording?.segment_duration_seconds || 300);
    const elapsed = Math.min(length, cam.recording?.segment_elapsed_seconds || 0);
    const label = field("recording");
    label.hidden = !isRecording && !isWaiting;
    label.classList.toggle("is-recording", isRecording);
    if (isRecording) {
      const total = mode === "motion" ? "" : ` / ${formatDuration(length)}`;
      setText(field("recording-text"), `Recording ${formatDuration(elapsed)}${total}`);
    } else {
      setText(field("recording-text"), "Waiting for motion");
    }
    field("loop").hidden = !isRecording;
    field("loop").style.setProperty("--loop-pct", `${((elapsed / length) * 100).toFixed(1)}%`);

    field("motion").hidden = !(cam.motion?.active && isOnline);
    field("night").hidden = !(cam.night_vision?.active && isOnline);

    SETTINGS.forEach((setting) => {
      const value =
        state.pendingSettings.get(`${cam.id}:${setting.key}`)?.value ?? setting.read(cam);
      card.querySelectorAll(`[data-setting="${setting.key}"]`).forEach((btn) => {
        btn.setAttribute("aria-pressed", String(btn.dataset.value === value));
      });
    });
  }

  function syncAddCamera() {
    let slot = cameraWall.querySelector(".add-camera");
    if (state.cameras.length !== 1) {
      slot?.remove();
      return;
    }
    if (!slot) {
      slot = document.createElement("button");
      slot.type = "button";
      slot.className = "add-camera";
      slot.innerHTML = `
        ${icon("plus")}
        <strong>Add a camera</strong>
        <span>Plug in another USB webcam, then press here.</span>
      `;
      slot.addEventListener("click", () => scanUsbCameras());
    }
    if (cameraWall.lastElementChild !== slot) cameraWall.appendChild(slot);
  }

  function renderCameras() {
    const cams = state.cameras;
    setText(badgeCameras, String(cams.length));

    cameraWall.querySelectorAll(".cam").forEach((card) => {
      const id = card.dataset.camId;
      if (!cams.some((c) => c.id === id)) {
        clearStreamReconnect(id);
        state.cameraOnlineState.delete(id);
        state.streamBackoffMs.delete(id);
        card.remove();
      }
    });

    cams.forEach((cam) => {
      let card = cameraWall.querySelector(`.cam[data-cam-id="${CSS.escape(cam.id)}"]`);
      if (!card) {
        card = createCameraCard(cam);
        cameraWall.appendChild(card);
      }
      updateCameraCard(card, cam);
    });

    syncAddCamera();
    syncLayout();
    syncStreamSources();

    const online = cams.filter((c) => c.online).length;
    const recording = cams.filter((c) => c.recording?.active).length;
    const waiting = cams.filter((c) => c.recording?.standby && c.online).length;
    setText(
      systemSummary,
      cams.length
        ? `${online} of ${cams.length} online. ${recording} recording${
            waiting ? `, ${waiting} waiting for motion` : ""
          }.`
        : "No cameras yet. Plug in a USB webcam, then press Find cameras."
    );

    if (state.settings) {
      const minutes = Math.round((state.settings.segment_duration_seconds || 300) / 60);
      const folder = state.settings.data_dir;
      setText(
        storageNote,
        `Clips of ${plural(minutes, "minute")}${folder ? `, kept in ${folder}` : ""}`
      );
    }

    populateCameraFilterOptions();
  }

  function populateCameraFilterOptions() {
    const known = new Map();
    state.cameras.forEach((c) => known.set(c.id, c.name));
    state.recordingCameras.forEach((c) => {
      if (!known.has(c.id)) {
        known.set(c.id, c.name || c.id);
      }
    });
    state.recordings.forEach((r) => {
      if (!known.has(r.camera_id)) {
        known.set(r.camera_id, r.camera_name || r.camera_id);
      }
    });

    const sig = [...known.entries()].map(([id, name]) => `${id}:${name}`).join(",");
    if (sig === state.lastCameraFilterSig) return;
    state.lastCameraFilterSig = sig;

    const previous = filterCamera.value;
    filterCamera.innerHTML = `<option value="">All cameras</option>`;
    known.forEach((name, id) => {
      const opt = document.createElement("option");
      opt.value = id;
      opt.textContent = name;
      filterCamera.appendChild(opt);
    });
    if (known.has(previous)) {
      filterCamera.value = previous;
    }
  }

  // ---------------- STORAGE ----------------
  function renderStorage() {
    const st = state.storage;
    if (!st) return;

    const count = st.recordings_count || 0;
    const used = st.recordings_bytes || 0;
    const free = st.disk_free_bytes || 0;
    const capGb = Number(st.max_storage_gb || 0);
    // Without a limit the disk is the limit.
    const limit = capGb > 0 ? capGb * 1024 ** 3 : used + free;
    const pct = `${Math.min(100, (used / (limit || 1)) * 100).toFixed(1)}%`;
    const usage = capGb > 0 ? `${formatGb(used)} of ${capGb} GB` : formatBytes(used);

    setText(badgeRecordings, String(count));
    setText(storagePillMeta, usage);
    storagePillBtn.setAttribute("aria-label", `Storage settings, ${usage} used`);
    storageBarFill.style.setProperty("--usage-pct", pct);
    modalGauge.style.setProperty("--usage-pct", pct);

    setText(modalStoragePath, st.data_dir || "");
    setText(modalRecUsed, formatBytes(used));
    setText(modalRecCap, capGb > 0 ? `Used of ${capGb} GB` : "Used, no limit");
    setText(modalRecCount, String(count));
    setText(modalRecKept, st.locked_count ? `Clips, ${st.locked_count} kept` : "Clips");
    setText(modalDiskFree, formatBytes(free));
  }

  // ---------------- RECORDINGS ----------------
  let playerBuffering = false;

  function syncPlayerOverlay() {
    const hasClip = Boolean(state.selectedClipId);
    videoCenterOverlay.hidden = !hasClip;
    if (!hasClip) {
      playerBuffering = false;
      centerBufferRing.hidden = true;
      return;
    }

    const paused = recordingPlayer.paused || recordingPlayer.ended;
    const showBuffer = playerBuffering && !paused;

    videoCenterOverlay.classList.toggle("is-paused", paused);
    videoCenterOverlay.classList.toggle("is-playing", !paused);
    videoCenterOverlay.classList.toggle("is-buffering", showBuffer);
    centerBufferRing.hidden = !showBuffer;

    btnCenterAction.tabIndex = paused ? 0 : -1;
    btnCenterAction.setAttribute("aria-hidden", String(!paused));
    btnCenterAction.setAttribute(
      "aria-label",
      paused ? "Play video" : "Pause video"
    );
  }

  // Click on Play / Pause button in center
  btnCenterAction.addEventListener("click", (e) => {
    e.stopPropagation();
    if (!state.selectedClipId) return;

    if (recordingPlayer.paused || recordingPlayer.ended) {
      if (recordingPlayer.readyState < 3) {
        playerBuffering = true;
      }
      recordingPlayer.play().catch(() => {
        playerBuffering = false;
        syncPlayerOverlay();
      });
      syncPlayerOverlay();
    } else {
      playerBuffering = false;
      recordingPlayer.pause();
      syncPlayerOverlay();
    }
  });

  recordingPlayer.addEventListener("play", () => {
    if (recordingPlayer.readyState < 3) {
      playerBuffering = true;
    }
    syncPlayerOverlay();
  });

  recordingPlayer.addEventListener("playing", () => {
    playerBuffering = false;
    syncPlayerOverlay();
  });

  recordingPlayer.addEventListener("canplay", () => {
    playerBuffering = false;
    syncPlayerOverlay();
  });

  recordingPlayer.addEventListener("waiting", () => {
    if (!recordingPlayer.paused) {
      playerBuffering = true;
      syncPlayerOverlay();
    }
  });

  recordingPlayer.addEventListener("stalled", () => {
    if (!recordingPlayer.paused) {
      playerBuffering = true;
      syncPlayerOverlay();
    }
  });

  recordingPlayer.addEventListener("pause", () => {
    playerBuffering = false;
    syncPlayerOverlay();
  });

  recordingPlayer.addEventListener("ended", () => {
    playerBuffering = false;
    syncPlayerOverlay();
  });

  recordingPlayer.addEventListener("loadedmetadata", () => {
    recordingPlayer.playbackRate = state.playbackSpeed;
  });

  recordingPlayer.addEventListener("error", () => {
    playerBuffering = false;
    syncPlayerOverlay();
  });

  function selectClip(clipOrId, { scrollToPlayer = false } = {}) {
    let clip = null;
    if (clipOrId && typeof clipOrId === "object") {
      clip = clipOrId;
    } else if (clipOrId) {
      clip =
        state.recordings.find((r) => r.id === clipOrId) ||
        (state.selectedClip && state.selectedClip.id === clipOrId
          ? state.selectedClip
          : null);
    }
    state.selectedClip = clip;
    state.selectedClipId = clip ? clip.id : null;
    playerBuffering = false;

    clipList.querySelectorAll(".clip").forEach(markSelected);

    if (!clip) {
      recordingPlayer.pause();
      recordingPlayer.removeAttribute("src");
      recordingPlayer.removeAttribute("poster");
      recordingPlayer.load();
      videoCenterOverlay.hidden = true;
      theaterPlaceholder.hidden = false;
      theaterBar.hidden = true;
      return;
    }

    theaterPlaceholder.hidden = true;
    theaterBar.hidden = false;

    recordingPlayer.pause();
    if (clip.thumbnail_url) {
      recordingPlayer.poster = clip.thumbnail_url;
    } else {
      recordingPlayer.removeAttribute("poster");
    }

    recordingPlayer.src = clip.video_url;
    recordingPlayer.defaultPlaybackRate = state.playbackSpeed;
    recordingPlayer.playbackRate = state.playbackSpeed;
    recordingPlayer.load();
    syncPlayerOverlay();

    updatePlayerHeader(clip);

    if (scrollToPlayer) {
      const rect = player.getBoundingClientRect();
      if (rect.top < 0 || rect.bottom > window.innerHeight) {
        const behavior = window.matchMedia("(prefers-reduced-motion: reduce)").matches
          ? "auto"
          : "smooth";
        player.scrollIntoView({ behavior, block: "start" });
      }
    }
  }

  function markSelected(row) {
    const selected = row.dataset.clipId === state.selectedClipId;
    row.classList.toggle("is-selected", selected);
    row.querySelector(".clip-open").setAttribute("aria-current", String(selected));
  }

  function updatePlayerHeader(clip) {
    playerClipTitle.textContent = clip.camera_name;
    playerClipTime.textContent = formatClipDateTime(clip.started_at);
    playerClipMeta.textContent = [
      `${formatDuration(clip.duration_seconds)} long`,
      formatBytes(clip.size_bytes),
      clip.width && clip.height ? `${clip.width}×${clip.height}` : null,
      clip.filename,
    ]
      .filter(Boolean)
      .join(", ");

    renderMotion(clip);

    starLabel.textContent = clip.locked ? "Kept" : "Keep";
    btnToggleStar.setAttribute("aria-pressed", String(Boolean(clip.locked)));
    btnToggleStar.title = clip.locked
      ? "Never deleted. Press to stop keeping it."
      : "Never delete this clip";

    btnDownloadClip.href = clip.download_url;
    btnDownloadClip.download = `EYEz_${clip.camera_id}_${clip.date}_${clip.filename}`;

    btnDeleteClip.disabled = Boolean(clip.locked);
    btnDeleteClip.title = clip.locked
      ? "Stop keeping it before deleting"
      : "Delete this clip";

    const idx = state.recordings.findIndex((r) => r.id === clip.id);
    if (idx >= 0) {
      btnPrevClip.disabled = idx === 0 && !state.pagination.hasPrev;
      btnNextClip.disabled =
        idx === state.recordings.length - 1 && !state.pagination.hasNext;
    } else {
      btnPrevClip.disabled = true;
      btnNextClip.disabled = true;
    }
  }

  // Where in the clip something moved: a strip to look at, and buttons that jump there.
  function renderMotion(clip) {
    const events = Array.isArray(clip.motion_events) ? clip.motion_events : [];
    playerMotion.hidden = events.length === 0 && !clip.has_motion;
    playerMotionTrack.hidden = events.length === 0;
    playerMotionTrack.replaceChildren();

    const label = document.createElement("strong");
    label.textContent = events.length ? "Motion at" : "Motion in this clip";
    playerMotionEvents.replaceChildren(label);

    const duration = Math.max(1, Number(clip.duration_seconds || 0));
    events.forEach((ev) => {
      const start = Math.max(0, Number(ev.start_sec || 0));
      const end = Math.max(start, Number(ev.end_sec || 0));
      const mark = document.createElement("span");
      mark.style.setProperty("--from", `${Math.min(100, (start / duration) * 100)}%`);
      mark.style.setProperty("--for", `${Math.min(100, ((end - start) / duration) * 100)}%`);
      playerMotionTrack.appendChild(mark);
    });

    events.slice(0, 12).forEach((ev) => {
      const start = Math.max(0, Number(ev.start_sec || 0));
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "btn";
      btn.textContent = formatDuration(start);
      btn.title = `Play from ${formatDuration(start)} (${Number(ev.peak_pct || 0).toFixed(1)}% of the picture moved)`;
      btn.addEventListener("click", () => {
        recordingPlayer.currentTime = Math.max(0, start - 1);
        recordingPlayer.play().catch(() => {});
      });
      playerMotionEvents.appendChild(btn);
    });
    if (events.length > 12) {
      const more = document.createElement("span");
      more.textContent = `and ${events.length - 12} more`;
      playerMotionEvents.appendChild(more);
    }
  }

  function getDeletableClips() {
    return state.recordings.filter((r) => !r.locked);
  }

  function syncBulkSelectionUi() {
    const deletable = getDeletableClips();
    const deletableIds = new Set(deletable.map((r) => r.id));

    // Prune any checked IDs that are no longer visible or are kept now
    for (const id of Array.from(state.checkedClipIds)) {
      if (!deletableIds.has(id)) {
        state.checkedClipIds.delete(id);
      }
    }

    const checkedCount = state.checkedClipIds.size;
    const totalDeletable = deletable.length;

    clipSelectedLabel.textContent = checkedCount ? `${checkedCount} selected` : "Select all";
    btnDeleteSelected.disabled = checkedCount === 0;

    checkboxSelectAll.disabled = totalDeletable === 0;
    checkboxSelectAll.checked =
      totalDeletable > 0 && checkedCount === totalDeletable;
    checkboxSelectAll.indeterminate =
      checkedCount > 0 && checkedCount < totalDeletable;

    clipList.querySelectorAll(".clip").forEach((row) => {
      const id = row.dataset.clipId;
      const isChecked = state.checkedClipIds.has(id);
      const cb = row.querySelector("input");
      if (cb) cb.checked = isChecked;
    });
  }

  function renderRecordingsList() {
    const recs = state.recordings;
    const { page, pageSize, totalCount, totalPages, totalBytes, hasPrev, hasNext } =
      state.pagination;
    const { cameraId, date, starredOnly, motionOnly } = state.filters;
    const filtered = Boolean(cameraId || date || starredOnly || motionOnly);

    const kind = filtered ? "matching clip" : "clip";
    clipCountLabel.textContent = totalCount
      ? `${plural(totalCount, kind)}, ${formatBytes(totalBytes)}`
      : `No ${kind}s${filtered ? "" : " yet"}`;
    recordingsEmpty.hidden = totalCount > 0;
    recordingsEmpty.textContent = filtered
      ? "No clips match. Change the camera, date, Motion or Kept."
      : "Clips show up here when they finish recording.";

    clipPagination.hidden = totalPages <= 1;
    const first = (page - 1) * pageSize + 1;
    clipPageLabel.textContent = `${first} to ${first + recs.length - 1} of ${totalCount}`;
    btnPagePrev.disabled = !hasPrev;
    btnPageNext.disabled = !hasNext;

    const currentDate = filterDate.value;
    filterDate.innerHTML = `<option value="">All dates</option>`;
    state.dates.forEach((d) => {
      const opt = document.createElement("option");
      opt.value = d;
      const day = new Date(`${d}T00:00:00`);
      opt.textContent = Number.isNaN(day.getTime()) ? d : formatDate(day);
      filterDate.appendChild(opt);
    });
    if (state.dates.includes(currentDate)) {
      filterDate.value = currentDate;
    }

    populateCameraFilterOptions();

    clipList.innerHTML = "";
    recs.forEach((clip, index) => {
      const when = formatClipDateTime(clip.started_at, { seconds: false });
      const li = document.createElement("li");
      li.className = "clip";
      li.dataset.clipId = clip.id;
      li.innerHTML = `
        <label class="clip-check"><input type="checkbox" /></label>
        <button type="button" class="clip-open">
          <span class="screen">
            ${clip.thumbnail_url ? `<img src="${clip.thumbnail_url}" alt="" width="480" height="270" loading="lazy" />` : ""}
            <span class="clip-length">${formatDuration(clip.duration_seconds)}</span>
          </span>
          <span class="clip-text">
            <span class="clip-name"></span>
            <span class="muted clip-when"></span>
            <span class="muted">${formatBytes(clip.size_bytes)}</span>
          </span>
          <span class="clip-marks">
            ${clip.has_motion ? `${icon("motion")}<span class="visually-hidden">Motion</span>` : ""}
            ${clip.locked ? `${icon("star", "icon-kept")}<span class="visually-hidden">Kept</span>` : ""}
          </span>
        </button>
      `;
      li.querySelector(".clip-name").textContent = clip.camera_name;
      li.querySelector(".clip-when").textContent = when;

      const cb = li.querySelector("input");
      cb.disabled = Boolean(clip.locked);
      cb.setAttribute(
        "aria-label",
        `${clip.locked ? "Kept, can't be selected" : "Select"}: ${clip.camera_name}, ${when}`
      );
      if (clip.locked) {
        cb.parentElement.title = "Kept clips can't be deleted";
      }

      cb.addEventListener("click", (e) => {
        const targetChecked = cb.checked;

        // Shift+Click range selection across the clips on this page that can be deleted
        if (e.shiftKey && state.lastCheckedIndex !== null) {
          const start = Math.min(state.lastCheckedIndex, index);
          const end = Math.max(state.lastCheckedIndex, index);
          for (let i = start; i <= end; i += 1) {
            const item = state.recordings[i];
            if (item && !item.locked) {
              if (targetChecked) {
                state.checkedClipIds.add(item.id);
              } else {
                state.checkedClipIds.delete(item.id);
              }
            }
          }
        } else if (targetChecked) {
          state.checkedClipIds.add(clip.id);
        } else {
          state.checkedClipIds.delete(clip.id);
        }

        state.lastCheckedIndex = index;
        syncBulkSelectionUi();
      });

      li.querySelector(".clip-open").addEventListener("click", () =>
        selectClip(clip.id, { scrollToPlayer: true })
      );
      markSelected(li);
      clipList.appendChild(li);
    });

    syncBulkSelectionUi();

    if (state.selectedClipId) {
      const onPage = recs.find((r) => r.id === state.selectedClipId);
      if (onPage) {
        state.selectedClip = onPage;
      }
      if (state.selectedClip) {
        updatePlayerHeader(state.selectedClip);
      } else {
        selectClip(null);
      }
    }
  }

  speedButtons.forEach((btn) => {
    btn.addEventListener("click", () => {
      const speed = Number(btn.dataset.speed || 1);
      state.playbackSpeed = speed;
      recordingPlayer.defaultPlaybackRate = speed;
      recordingPlayer.playbackRate = speed;
      speedButtons.forEach((b) =>
        b.setAttribute("aria-pressed", String(Number(b.dataset.speed) === speed))
      );
    });
  });

  async function goToRecordingsPage(
    targetPage,
    { selectEdge = null, scrollList = true } = {}
  ) {
    if (state.isPaging) return;
    state.isPaging = true;
    try {
      const res = await fetchRecordings({
        page: Math.max(1, targetPage),
        clearCheckedOnSuccess: true,
      });
      if (!res.ok) return;
      if (selectEdge === "first" && state.recordings.length > 0) {
        selectClip(state.recordings[0]);
      } else if (selectEdge === "last" && state.recordings.length > 0) {
        selectClip(state.recordings[state.recordings.length - 1]);
      }
      if (scrollList) {
        const header = parseFloat(getComputedStyle(document.documentElement).scrollPaddingTop);
        if (library.getBoundingClientRect().top < (header || 0)) {
          library.scrollIntoView({ block: "start" });
        }
      }
    } finally {
      state.isPaging = false;
    }
  }

  btnPagePrev.addEventListener("click", () => {
    if (state.pagination.hasPrev) {
      goToRecordingsPage(state.pagination.page - 1);
    }
  });

  btnPageNext.addEventListener("click", () => {
    if (state.pagination.hasNext) {
      goToRecordingsPage(state.pagination.page + 1);
    }
  });

  btnPrevClip.addEventListener("click", async () => {
    const idx = state.recordings.findIndex((r) => r.id === state.selectedClipId);
    if (idx > 0) {
      selectClip(state.recordings[idx - 1]);
    } else if (idx === 0 && state.pagination.hasPrev) {
      await goToRecordingsPage(state.pagination.page - 1, {
        selectEdge: "last",
        scrollList: false,
      });
    }
  });

  btnNextClip.addEventListener("click", async () => {
    const idx = state.recordings.findIndex((r) => r.id === state.selectedClipId);
    if (idx >= 0 && idx < state.recordings.length - 1) {
      selectClip(state.recordings[idx + 1]);
    } else if (
      idx === state.recordings.length - 1 &&
      state.pagination.hasNext
    ) {
      await goToRecordingsPage(state.pagination.page + 1, {
        selectEdge: "first",
        scrollList: false,
      });
    }
  });

  btnToggleStar.addEventListener("click", async () => {
    const clip = state.selectedClip;
    if (!clip) return;
    try {
      const data = await apiJson(
        `/api/recordings/lock/${encodeURI(clip.id)}`,
        {
          method: "PATCH",
          body: JSON.stringify({ locked: !clip.locked }),
        }
      );
      const updated = data.recording;
      state.selectedClip = updated;
      const idx = state.recordings.findIndex((r) => r.id === clip.id);
      if (idx >= 0) state.recordings[idx] = updated;
      showToast(
        updated.locked
          ? "Kept. This clip is never deleted."
          : "No longer kept"
      );
      await fetchRecordings();
      refreshCameras();
    } catch (err) {
      showToast(err.message);
    }
  });

  btnDeleteClip.addEventListener("click", async () => {
    const clip = state.selectedClip;
    if (!clip || clip.locked) return;
    const when = formatClipDateTime(clip.started_at);
    if (
      !(await confirmDelete(
        "Delete this clip?",
        `${clip.camera_name}, ${when}. This can't be undone.`
      ))
    ) {
      return;
    }
    try {
      await apiJson(`/api/recordings/item/${encodeURI(clip.id)}`, {
        method: "DELETE",
      });
      if (state.selectedClipId === clip.id) selectClip(null);
      showToast("Clip deleted");
      await fetchRecordings();
      await refreshCameras();
    } catch (err) {
      showToast(err.message);
    }
  });

  filterCamera.addEventListener("change", () => {
    state.filters.cameraId = filterCamera.value;
    fetchRecordings({ page: 1, clearCheckedOnSuccess: true });
  });

  filterDate.addEventListener("change", () => {
    state.filters.date = filterDate.value;
    fetchRecordings({ page: 1, clearCheckedOnSuccess: true });
  });

  btnFilterStarred.addEventListener("click", () => {
    state.filters.starredOnly = !state.filters.starredOnly;
    btnFilterStarred.setAttribute("aria-pressed", String(state.filters.starredOnly));
    fetchRecordings({ page: 1, clearCheckedOnSuccess: true });
  });

  btnFilterMotion.addEventListener("click", () => {
    state.filters.motionOnly = !state.filters.motionOnly;
    btnFilterMotion.setAttribute("aria-pressed", String(state.filters.motionOnly));
    fetchRecordings({ page: 1, clearCheckedOnSuccess: true });
  });

  btnRefreshRecordings.addEventListener("click", async () => {
    const res = await fetchRecordings({ forceRefresh: true });
    if (res.ok) showToast("List refreshed");
  });

  checkboxSelectAll.addEventListener("change", () => {
    const deletable = getDeletableClips();
    if (checkboxSelectAll.checked) {
      deletable.forEach((c) => state.checkedClipIds.add(c.id));
    } else {
      state.checkedClipIds.clear();
    }
    state.lastCheckedIndex = null;
    syncBulkSelectionUi();
  });

  btnDeleteSelected.addEventListener("click", async () => {
    const ids = Array.from(state.checkedClipIds);
    if (ids.length === 0) return;
    if (
      !(await confirmDelete(
        `Delete ${plural(ids.length, "clip")}?`,
        "This can't be undone."
      ))
    ) {
      return;
    }

    btnDeleteSelected.disabled = true;
    try {
      const data = await apiJson("/api/recordings/bulk-delete", {
        method: "POST",
        body: JSON.stringify({ ids }),
      });
      const deletedSet = new Set(data.deleted || []);
      if (state.selectedClipId && deletedSet.has(state.selectedClipId)) {
        selectClip(null);
      }
      state.checkedClipIds.clear();
      state.lastCheckedIndex = null;
      const count = data.deleted_count || 0;
      const skipped = (data.skipped_locked || []).length;
      showToast(
        skipped > 0
          ? `${plural(count, "clip")} deleted, ${skipped} kept`
          : `${plural(count, "clip")} deleted`
      );
      await fetchRecordings();
      await refreshCameras();
    } catch (err) {
      showToast(err.message || "Couldn't delete the clips");
      syncBulkSelectionUi();
    }
  });

  // ---------------- DIALOGS ----------------
  storagePillBtn.addEventListener("click", () => {
    if (state.settings) {
      inputMaxGb.value = String(state.settings.max_storage_gb ?? 50);
      inputMaxDays.value = String(state.settings.max_retention_days ?? 7);
      inputSegMinutes.value = String(
        Math.max(1, Math.round((state.settings.segment_duration_seconds || 300) / 60))
      );
      inputAutoRecord.checked = Boolean(state.settings.auto_record_new_cameras);
    }
    renderStorage();
    dialogStorage.showModal();
  });

  btnCloseStorage.addEventListener("click", () => dialogStorage.close());
  btnCancelStorage.addEventListener("click", () => dialogStorage.close());

  formStorage.addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      const payload = {
        max_storage_gb: Number(inputMaxGb.value),
        max_retention_days: Number(inputMaxDays.value),
        segment_duration_seconds: Math.max(1, Number(inputSegMinutes.value)) * 60,
        auto_record_new_cameras: inputAutoRecord.checked,
      };
      const data = await apiJson("/api/storage/settings", {
        method: "PATCH",
        body: JSON.stringify(payload),
      });
      state.settings = data.settings;
      state.storage = data.storage;
      renderStorage();
      renderCameras();
      if (state.activeTab === "recordings") {
        fetchRecordings();
      }
      dialogStorage.close();
      showToast("Storage settings saved");
    } catch (err) {
      showToast(err.message);
    }
  });

  btnRunCleanup.addEventListener("click", async () => {
    try {
      const data = await apiJson("/api/storage/cleanup", { method: "POST" });
      state.storage = data.storage;
      renderStorage();
      if (state.activeTab === "recordings") {
        fetchRecordings();
      }
      const n = data.cleanup?.deleted_count || 0;
      showToast(
        n > 0
          ? `${plural(n, "clip")} deleted, ${formatBytes(data.cleanup.reclaimed_bytes)} freed`
          : "Nothing to delete: every clip is within the limits"
      );
    } catch (err) {
      showToast(err.message);
    }
  });

  btnCloseRename.addEventListener("click", () => dialogRename.close());
  btnCancelRename.addEventListener("click", () => dialogRename.close());

  formRename.addEventListener("submit", async (e) => {
    e.preventDefault();
    const camId = state.renamingCameraId;
    const newName = inputCameraName.value.trim();
    if (!camId || !newName) return;
    try {
      await apiJson(`/api/cameras/${encodeURIComponent(camId)}`, {
        method: "PATCH",
        body: JSON.stringify({ name: newName }),
      });
      dialogRename.close();
      showToast(`Renamed to ${newName}`);
      await refreshCameras();
    } catch (err) {
      showToast(err.message);
    }
  });

  async function scanUsbCameras() {
    btnScanCameras.disabled = true;
    try {
      const data = await apiJson("/api/cameras/scan", { method: "POST" });
      state.cameras = data.cameras || [];
      renderCameras();
      showToast(`Found ${plural(state.cameras.length, "camera")}`);
    } catch (err) {
      showToast(err.message);
    } finally {
      btnScanCameras.disabled = false;
    }
  }

  btnScanCameras.addEventListener("click", () => scanUsbCameras());

  // ---------------- DATA FETCHING ----------------
  let cameraFetch = null;

  // Joins a request already under way.
  function fetchCameras() {
    cameraFetch ??= loadCameras().finally(() => {
      cameraFetch = null;
    });
    return cameraFetch;
  }

  // After a change: a request sent before it would still bring the old state.
  async function refreshCameras() {
    await cameraFetch;
    await fetchCameras();
  }

  async function loadCameras() {
    let data;
    try {
      data = await apiJson("/api/cameras");
    } catch {
      setText(systemSummary, "Can't reach EYEz. Trying again…");
      return;
    }
    state.cameras = data.cameras || [];
    state.storage = data.storage || null;
    state.settings = data.settings || null;
    renderCameras();
    renderStorage();
  }

  async function fetchRecordings({
    page = state.pagination.page,
    forceRefresh = false,
    clearCheckedOnSuccess = false,
  } = {}) {
    const reqId = ++state.recordingsReqSeq;
    const requestedSelectedId = state.selectedClipId;
    const params = new URLSearchParams();
    if (state.filters.cameraId) params.set("camera_id", state.filters.cameraId);
    if (state.filters.date) params.set("date", state.filters.date);
    if (state.filters.starredOnly) params.set("starred_only", "true");
    if (state.filters.motionOnly) params.set("motion_only", "true");
    if (requestedSelectedId) params.set("selected_id", requestedSelectedId);
    params.set("page", String(Math.max(1, page)));
    params.set("page_size", String(RECORDINGS_PAGE_SIZE));
    if (forceRefresh) params.set("refresh", "1");
    try {
      const data = await apiJson(`/api/recordings?${params.toString()}`);
      if (reqId !== state.recordingsReqSeq) {
        return { ok: false, superseded: true };
      }
      const dates = data.dates || [];
      if (state.filters.date && !dates.includes(state.filters.date)) {
        state.filters.date = "";
        filterDate.value = "";
        return fetchRecordings({
          page: 1,
          clearCheckedOnSuccess: true,
        });
      }
      if (clearCheckedOnSuccess) {
        state.checkedClipIds.clear();
        state.lastCheckedIndex = null;
      }
      state.recordings = data.recordings || [];
      state.dates = dates;
      state.recordingCameras = data.recording_cameras || [];
      state.storage = data.storage || state.storage;
      const p = data.pagination;
      if (p) {
        state.pagination = {
          page: p.page,
          pageSize: p.page_size,
          totalCount: p.total_count,
          totalPages: p.total_pages,
          totalBytes: p.total_bytes,
          hasPrev: Boolean(p.has_prev),
          hasNext: Boolean(p.has_next),
        };
      } else {
        const totalBytes = state.recordings.reduce(
          (acc, r) => acc + (r.size_bytes || 0),
          0
        );
        state.pagination = {
          page: 1,
          pageSize: RECORDINGS_PAGE_SIZE,
          totalCount: state.recordings.length,
          totalPages: 1,
          totalBytes,
          hasPrev: false,
          hasNext: false,
        };
      }
      if (
        requestedSelectedId &&
        state.selectedClipId === requestedSelectedId &&
        Object.prototype.hasOwnProperty.call(data, "selected_clip")
      ) {
        if (!data.selected_clip) {
          selectClip(null);
        } else {
          state.selectedClip = data.selected_clip;
        }
      }
      renderStorage();
      renderRecordingsList();
      return { ok: true };
    } catch (err) {
      if (reqId === state.recordingsReqSeq) {
        showToast(err.message || "Couldn't load the clips");
      }
      return { ok: false };
    }
  }

  document.addEventListener("visibilitychange", () => {
    syncStreamSources();
    if (!document.hidden) {
      fetchCameras();
    }
  });

  // ---------------- LINKS FROM ALERTS ----------------
  // /?camera=cam-0&at=2026-12-13T20:41:00 plays the clip covering that moment. Alerts go out
  // while the clip is still being recorded, so wait for it to finish if need be.
  async function openLinkedClip(cameraId, at) {
    const title = theaterPlaceholder.querySelector("h2");
    const text = theaterPlaceholder.querySelector("p");
    const original = [title.textContent, text.textContent];
    const query = new URLSearchParams({ camera_id: cameraId, at });
    setActiveTab("recordings");
    title.textContent = "Finding the clip";
    text.textContent = "";
    // Stop as soon as the viewer picks something else.
    while (state.activeTab === "recordings" && !state.selectedClipId) {
      let found = null;
      try {
        found = await apiJson(`/api/recordings/at?${query}`);
      } catch {
        // Connection trouble: try again below.
      }
      if (state.activeTab !== "recordings" || state.selectedClipId) break;
      if (found && found.recording) {
        selectClip(found.recording, { scrollToPlayer: true });
        recordingPlayer.muted = true; // browsers only autoplay muted video
        recordingPlayer.play().catch(() => {});
        fetchRecordings();
        break;
      }
      if (found && !found.pending) {
        title.textContent = "Clip not available";
        text.textContent = "It was deleted, or nothing was recorded at that time.";
        return;
      }
      title.textContent = found ? "Still recording" : "Connecting";
      text.textContent = found ? "The clip plays here as soon as it is finished." : "";
      await new Promise((resolve) => window.setTimeout(resolve, 2000));
    }
    [title.textContent, text.textContent] = original;
  }

  // Boot
  const link = new URLSearchParams(window.location.search);
  if (link.get("camera") && link.get("at")) {
    openLinkedClip(link.get("camera"), link.get("at"));
  }
  fetchCameras();
  window.setInterval(() => {
    if (!document.hidden) {
      fetchCameras();
    }
  }, 2000);
})();
