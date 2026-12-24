# EYEz — Project & Architecture Documentation

> **Single Source of Truth:** This document (`docs/DOCUMENTATION.md`) is synchronized with `docs/DOCUMENTATION.html` via `python scripts/sync_docs.py`. Every feature change, API addition, or architectural decision must be recorded here and synced.

---

## 1. Overview

**EYEz (`surveillance_cam`)** is a lightweight, local-first multi-camera home surveillance application built with Python, FastAPI, OpenCV, and PyAV. It turns a Windows PC with one or more USB webcams into a Network Video Recorder (NVR) with continuous 5-minute H.264 loop recording, structured disk storage on `C:`, rolling retention cleanup, and a two-tab dashboard in the look of vishnugops.com, light and dark (`docs/DESIGN.md`).

### Current Feature Set (`v0.9.0`)

- **Multi-Camera USB Auto-Discovery:** Automatically scans connected USB webcams on startup and on demand (**Find cameras**), pulls Windows PnP friendly device names, and persists per-camera configuration.
- **Live Multi-Camera Streaming (`30 FPS` MJPG):** Independent background capture thread per camera using DirectShow constructor parameters (`CAP_PROP_FOURCC=MJPG`) serving simultaneous MJPEG viewers without hardware contention.
- **Continuous 5-Minute H.264 Loop Recording:** Dedicated per-camera PyAV encoder thread recording browser-playable MP4 loops (`libx264` + `yuv420p` + `faststart`) with wall-clock PTS timing and auto-generated JPEG thumbnails.
- **Structured `C:\SurveillanceData` Storage:** Organizes recordings by `<camera_id>/<YYYY-MM-DD>/<HH-MM-SS>.mp4` alongside `.jpg` thumbnails, `.meta.json` sidecars, snapshots, and `config.json`.
- **Rolling Storage Retention & Star Protection:** Automatically deletes the oldest unstarred clips past the configured size cap (default **50 GB**) or retention window (default **7 days**). Starred/locked clips are immune to automatic cleanup and manual deletion.
- **Two-Tab Dashboard (light and dark):**
  - **Cameras:** Multi-column Grid view with labeled camera cards , recording, sensitivity and night vision switches on each, an **Add a camera** card when 1 camera is connected, and a Focus view with one large camera beside its controls.
  - **Recordings:** Integrated HTML5 `<video>` theater with HTTP `206 Partial Content` scrubbing, `0.5× / 1× / 2× / 4×` speed controls, prev/next loop stepping, a strip showing where something moved, camera/date/motion/kept filters, **Keep**, download, and delete.

---

## 2. System Architecture

### Module Map

| File | Responsibility |
| --- | --- |
| `app.py` | FastAPI application factory, lifespan hooks, MJPEG streaming endpoints, REST APIs for cameras/recordings/storage, and CLI entrypoint. |
| `camera.py` | `CameraManager` (USB auto-discovery, Windows friendly name lookup, periodic retention sweep) and `CameraStream` (per-camera capture thread, motion detection, night vision hook, timestamp HUD, MJPEG encoding, `frame_hooks`). |
| `motion.py` | `MotionDetector` — per-camera lightweight EMA frame-differencing motion detector (`160×90` grayscale + `IMREAD_REDUCED_GRAYSCALE_8` DCT decode on Pi, two-speed background model, global lighting-shift guard, persistence & hold). |
| `night_vision.py` | `NightVisionProcessor` — per-camera low-light software night vision (`auto` / `on` / `off`) with luminance hysteresis, precomputed shadow-lift gamma LUT, `YCrCb` CLAHE contrast, and motion-aware temporal denoising. |
| `recorder.py` | `LoopRecorder` — isolated per-camera encoder thread converting BGR frames into rotating H.264 MP4 segments, thumbnails, and metadata sidecars. |
| `storage.py` | `StorageManager` — structured path allocation under `C:\SurveillanceData`, path-traversal validation, clip indexing, star/lock persistence, and two-pass rolling retention cleanup. |
| `config.py` | `AppSettings` and thread-safe `ConfigStore` persisted atomically to `C:\SurveillanceData\config.json`. |
| `static/index.html` | Semantic two-tab dashboard shell + native `<dialog>` modals for storage settings and camera renaming. |
| `static/styles.css` | The design system: tokens written once as `light-dark()`, shared looks, components, then each page. Rules in `docs/DESIGN.md`. |
| `static/fonts/` | Locally bundled Big Shoulders and Instrument Sans (variable `.woff2`, OFL in `OFL.txt`), so the page works offline. |
| `static/app.js` | Theme, state management, camera wall reconciliation, bandwidth-saving stream pausing on tab switch, recording theater controls, and API polling. |
| `static/map.js` | The still survey map drawn behind the page on a canvas. |
| `scripts/sync_docs.py` | Deterministic generator converting `docs/DOCUMENTATION.md` into the standalone `docs/DOCUMENTATION.html` with drift checking (`--check`). |
| `eyez_service.py` | 24/7 Windows System Tray launcher & watchdog supervisor (single-instance Named Mutex, crash/hang auto-restart, `SetThreadExecutionState` sleep prevention, rotating logs). |
| `scripts/install_autostart.ps1` | Registers the interactive-session Windows Scheduled Task (`EYEz Surveillance`) with At-Logon + 1-minute auto-revive triggers and a Start Menu shortcut. |
| `scripts/uninstall_autostart.ps1` | Removes the Scheduled Task and stops running EYEz processes cleanly. |
| `scripts/status_eyez.ps1` | Prints Scheduled Task state, active PIDs, live API health, Tailscale status, and recent log entries. |
| `scripts/setup_tailscale.ps1` | Configures persistent, tailnet-only HTTPS access (`tailscale serve --bg --https=8443 http://127.0.0.1:8000`) without interfering with port `443` services or Funnel. |

### Data & Threading Flow

```text
USB Webcam #N
     │
     ▼
[CameraStream Capture Thread]  (OpenCV CAP_DSHOW + MJPG @ target FPS)
     │
     ├──► Optional frame_hooks (extensible for motion / AI detection)
     ├──► Optional timestamp + REC overlay
     │
     ├──► Non-blocking Queue (max 60 frames)
     │         │
     │         ▼
     │    [LoopRecorder Encoder Thread]  (PyAV libx264, yuv420p, movflags=faststart)
     │         │
     │         ▼  (every 5 min or on stop)
     │    C:\SurveillanceData\recordings\<cam_id>\<YYYY-MM-DD>\<HH-MM-SS>.{mp4,jpg,meta.json}
     │         │
     │         ▼
     │    [StorageManager.enforce_retention()]  (age pass -> size cap pass; skips starred)
     │
     └──► JPEG Encode ──► Condition Notify ──► FastAPI /api/cameras/{id}/stream (MJPEG)
                                                FastAPI /api/cameras/{id}/snapshot
```

---

## 3. Design Choices & Architectural Decisions (ADRs)

| ID | Decision | Rationale |
| --- | --- | --- |
| **ADR-01** | **FastAPI + Uvicorn over Flask** | Native async streaming (`StreamingResponse`), clean Pydantic request validation, built-in lifespan startup/shutdown hooks, and zero-friction readiness for future WebSockets/SSE alerts. |
| **ADR-02** | **Single capture thread per camera with `threading.Condition`** | USB webcams on Windows lock exclusively to one process/handle. Broadcasting encoded frames via a condition variable lets unlimited browser tabs view the same camera with zero busy-waiting. |
| **ADR-03** | **`CAP_DSHOW` + constructor `params` (`MJPG` fourcc) on Windows** | DirectShow opens USB webcams faster than MSMF on Windows, and passing `CAP_PROP_FOURCC=MJPG`, width, height, and FPS directly to the `cv2.VideoCapture(idx, CAP_DSHOW, params)` constructor negotiates hardware MJPG (~30 FPS at 720p) instead of silently staying in uncompressed YUY2 (~7.5 FPS). |
| **ADR-04** | **PyAV (`libx264` / `yuv420p` / `faststart`) over OpenCV `VideoWriter`** | OpenCV's default `mp4v` codec does not play in Chrome/Edge HTML5 `<video>` elements. PyAV bundles `libx264` directly inside `.venv` (no external `ffmpeg` install required) and produces compact, browser-native MP4s with instant HTTP range scrubbing. |
| **ADR-05** | **Wall-clock millisecond PTS (`codec_context.time_base = Fraction(1, 1000)`)** | USB webcam framerates fluctuate (e.g., 8–30.4 FPS). Setting both `stream.time_base` AND `stream.codec_context.time_base` to `Fraction(1, 1000)` prevents 30+ FPS frames from rounding to duplicate `1/30` ticks (which otherwise causes FFmpeg muxer `EINVAL`) and guarantees real-time playback speed. |
| **ADR-06** | **Atomic `.part.mp4` recording & startup recovery** | Recording into `.part.mp4` and renaming to `.mp4` on flush prevents the Recordings tab from listing incomplete/unplayable files. Stale `.part.mp4` files from power loss are cleaned on startup. |
| **ADR-07** | **Isolated recorder thread + bounded queue (`maxsize=60`)** | Decouples H.264 CPU encoding and disk writes from the capture thread so live MJPEG monitoring stays responsive even under multi-camera load. |
| **ADR-08** | **Two-pass rolling retention with Star/Lock immunity** | Protects `C:` from filling up during 24/7 recording (Pass 1: delete unlocked clips older than `max_retention_days`; Pass 2: delete oldest unlocked clips until under `max_storage_gb`), while guaranteeing starred clips are never pruned. |
| **ADR-09** | **Zero-build vanilla HTML/CSS/JS + pause streams on Recordings tab** | Keeps the stack lightweight with zero Node build pipeline. Pausing hidden MJPEG `<img>` elements when switching to Recordings frees browser decoding/network resources for smooth MP4 playback. |
| **ADR-10** | **Single-source Markdown → HTML doc sync (`scripts/sync_docs.py`)** | Keeps `docs/DOCUMENTATION.md` and standalone `docs/DOCUMENTATION.html` strictly synchronized with verifiable SHA-256 sync checks. |
| **ADR-11** | **vishnugops.com's design system, ported to plain CSS, with bundled fonts** | One look across the owner's sites. The system is copied, not shared, so EYEz stays build-free and works without internet; `docs/DESIGN.md` holds the rules. Replaced the matte-black and orange Iosevka look in `v0.9.0`. |
| **ADR-12** | **Per-camera Auto Software Night Vision (`night_vision.py`)** | Applies motion-aware temporal denoising + precomputed shadow-lift gamma LUT + `YCrCb` luminance CLAHE before both MJPEG streaming and H.264 recording, with hysteresis thresholds (`enter < 68`, `exit > 88`, `1.5s` hold) so lighting flickers never toggle mode rapidly. |
| **ADR-13** | **Interactive-Session Task Scheduler + System Tray Watchdog (`eyez_service.py`) over Session 0 Windows Service** | Windows 10/11 Session 0 services frequently lose DirectShow (`CAP_DSHOW`) / Camera Privacy access to USB webcams. Running `eyez_service.py` via an Interactive-logon Scheduled Task with At-Logon + 1-minute watchdog triggers, a Named Mutex (`Local\EYEzSurveillanceServiceMutex`), unlimited `ExecutionTimeLimit`, and `SetThreadExecutionState(ES_SYSTEM_REQUIRED)` delivers reliable 24/7 USB camera access, auto-revive on close/crash, and sleep prevention without blocking monitor power-off. |
| **ADR-14** | **Tailnet-Only HTTPS via `tailscale serve --https=8443` to `127.0.0.1:8000`** | Keeping EYEz bound strictly to `127.0.0.1:8000` avoids LAN exposure and Windows Firewall holes, guarantees continuous local recording when Tailscale pauses for Surfshark, and isolates EYEz on dedicated tailnet-only HTTPS port `8443` so port `443` Tailscale Funnel services remain untouched and EYEz is never exposed to the public internet. |

---

## 4. Storage Layout & Data Schema

All runtime data is stored under `C:\SurveillanceData` (overridable via `SURVEILLANCE_DATA_DIR` or `--data-dir`):

```text
C:\SurveillanceData\
├── config.json
├── logs\
│   └── eyez.log                     # Rotating watchdog + server logs (5 MB × 5)
├── snapshots\
│   └── cam-0_20261124_002510.jpg
└── recordings\
    └── cam-0\
        └── 2026-11-24\
            ├── 00-25-00.mp4         # Browser-playable H.264 MP4 (faststart)
            ├── 00-25-00.jpg         # 480px JPEG preview thumbnail
            └── 00-25-00.meta.json   # Sidecar metadata & lock status
```

### Recording Metadata Sidecar (`*.meta.json`)

```json
{
  "camera_id": "cam-0",
  "camera_name": "NexiGo N60 FHD Webcam",
  "started_at": "2026-11-24T00:25:00",
  "ended_at": "2026-11-24T00:30:00",
  "duration_seconds": 300.0,
  "width": 1280,
  "height": 720,
  "frames": 7420,
  "locked": false
}
```

### Persistent Configuration (`C:\SurveillanceData\config.json`)

```json
{
  "segment_duration_seconds": 300,
  "max_storage_gb": 50.0,
  "max_retention_days": 7,
  "auto_record_new_cameras": true,
  "cameras": {
    "cam-0": {
      "id": "cam-0",
      "index": 0,
      "name": "NexiGo N60 FHD Webcam",
      "enabled": true,
      "recording": true,
      "show_timestamp": true,
      "width": 1280,
      "height": 720,
      "fps": 30
    }
  }
}
```

---

## 5. API Reference

### Multi-Camera Endpoints

| Method | Endpoint | Description |
| --- | --- | --- |
| `GET` | `/api/cameras` | Returns all registered cameras with live telemetry, recording timers, storage stats, and settings. |
| `POST` | `/api/cameras/scan` | Probes USB indices (`0..max_probe_cameras`) and registers any newly connected cameras. |
| `PATCH` | `/api/cameras/{cam_id}` | Updates camera fields: `name`, `recording`, `record_mode` (`always\|motion\|off`), `motion_sensitivity` (`low\|medium\|high\|off`), `night_mode` (`auto\|on\|off`), `enabled`. Persists to `config.json`. |
| `GET` | `/api/cameras/{cam_id}/stream` | Live MJPEG stream (`multipart/x-mixed-replace; boundary=frame`). |
| `GET` | `/api/cameras/{cam_id}/snapshot` | Returns latest JPEG frame. Pass `?save=1` to also archive to `C:\SurveillanceData\snapshots\`. |

### Recordings & Playback Endpoints

| Method | Endpoint | Description |
| --- | --- | --- |
| `GET` | `/api/recordings` | Lists finalized clips (newest first, paginated). Query params: `camera_id`, `date` (`YYYY-MM-DD`), `starred_only` (`bool`), `motion_only` (`bool`), `page` (`int`, default `1`), `page_size` (`int`, default `25`), `selected_id`, `refresh` (`bool`). |
| `GET` | `/api/recordings/at` | The clip covering a moment: `camera_id`, `at` (local ISO time). Returns `{"recording": clip or null, "pending": bool}`; `pending` means it may still be recording. The page link `/?camera=<id>&at=<time>` plays that clip. |
| `GET` | `/api/recordings/media/{clip_id}` | Serves H.264 `.mp4` with HTTP `206 Partial Content` range support. Pass `?download=1` for attachment download. |
| `GET` | `/api/recordings/thumb/{clip_id}` | Serves the clip's JPEG preview thumbnail (`Cache-Control: max-age=3600`). |
| `PATCH` | `/api/recordings/lock/{clip_id}` | Sets `{"locked": true | false}` to star/protect or unprotect a clip. |
| `DELETE` | `/api/recordings/item/{clip_id}` | Deletes an unlocked clip + thumbnail + metadata. Returns `409 Conflict` if starred/locked. |
| `POST` | `/api/recordings/bulk-delete` | Deletes multiple unlocked clips (`{"ids": [...]}`), skipping any starred/locked clips safely and returning deleted/skipped counts + updated storage stats. |

### Storage & Retention Endpoints

| Method | Endpoint | Description |
| --- | --- | --- |
| `GET` | `/api/storage` | Returns `C:` disk space stats, total recordings bytes, clip/locked counts, and active retention settings. |
| `PATCH` | `/api/storage/settings` | Updates `max_storage_gb`, `max_retention_days`, `segment_duration_seconds`, and `auto_record_new_cameras`, then runs retention cleanup. |
| `POST` | `/api/storage/cleanup` | Manually triggers rolling retention cleanup immediately. |

### Legacy Convenience Aliases (First Camera)

| Method | Endpoint | Description |
| --- | --- | --- |
| `GET` | `/video_feed` | MJPEG stream of the first registered camera. |
| `GET` | `/snapshot` | Latest JPEG snapshot of the first registered camera. |
| `GET` / `POST` | `/api/backup/report` | Last clip backup result (`copied`, `failed`, `error`, `received_at`, `last_success_at`), stored in `backup-report.json`. Posted by `scripts/backup_clips.py --report`, read by `notify.py`. |
| `GET` | `/api/status` | Summary status (`cameras_total`, `cameras_online`, `cameras_recording`, `storage`). |

---

## 6. Configuration, Environment Variables & CLI

### Running the Server

```powershell
# 24/7 Production Mode (Windows System Tray + Auto-Start on Reboot + Crash/Close Auto-Revive)
.\scripts\install_autostart.ps1

# Check 24/7 service health, Tailscale URL & recent logs
.\scripts\status_eyez.ps1

# Configure persistent Tailscale tailnet-only HTTPS proxy (port 8443)
.\scripts\setup_tailscale.ps1

# Stop and remove 24/7 auto-start
.\scripts\uninstall_autostart.ps1

# Manual foreground run (for development)
.\.venv\Scripts\python.exe app.py
```

### Environment Variables

| Variable | Default | Purpose |
| --- | --- | --- |
| `SURVEILLANCE_DATA_DIR` | `C:\SurveillanceData` | Root directory for recordings, snapshots, and `config.json`. |
| `SURVEILLANCE_HOST` | `127.0.0.1` | Bind host (`0.0.0.0` to expose on LAN when ready). |
| `SURVEILLANCE_PORT` | `8000` | HTTP server port. |
| `SURVEILLANCE_SEGMENT_SECONDS` | `300` | Default continuous loop duration in seconds (5 minutes). |
| `SURVEILLANCE_MAX_STORAGE_GB` | `50.0` | Rolling storage budget in GB (`0` disables size cap). |
| `SURVEILLANCE_MAX_RETENTION_DAYS` | `7` | Rolling age retention in days (`0` disables age cap). |
| `SURVEILLANCE_AUTO_RECORD` | `true` | Automatically start loop recording on newly discovered cameras. |
| `SURVEILLANCE_WIDTH` | `1280` | Default requested capture width. |
| `SURVEILLANCE_HEIGHT` | `720` | Default requested capture height. |
| `SURVEILLANCE_FPS` | `30` | Default target capture FPS. |
| `SURVEILLANCE_JPEG_QUALITY` | `80` | MJPEG frame compression quality (`10–100`). |
| `SURVEILLANCE_MAX_CAMERAS` | `8` | Upper USB index bound for camera auto-discovery. |
| `SURVEILLANCE_PIPELINE` | `decode` (Windows) / `passthrough` (Linux) | Capture pipeline; see *Raspberry Pi / Linux* below. |
| `SURVEILLANCE_RECORD_FPS` | `0` (Windows) / `15` (Linux) | Frames per second written to recordings (`0` = every captured frame). |
| `SURVEILLANCE_LIVE_FPS` | `0` (Windows) / `10` (Linux) | Max frames per second sent to each live viewer (`0` = every frame). |
| `SURVEILLANCE_ENCODER` | `auto` | `auto` = `h264_v4l2m2m` (Pi hardware) on Linux when available, else `libx264`. |
| `SURVEILLANCE_HW_BITRATE_KBPS` | `1200` | Hardware encoder target bitrate (libx264 keeps CRF 26). |
| `SURVEILLANCE_RECORDER_QUEUE` | `60` (Windows) / `8` (Linux) | Max frames buffered per recorder before frames are dropped. |
| `SURVEILLANCE_NIGHT_VISION` | `full` (Windows) / `lite` (Linux) | `full` = denoise + gamma + CLAHE; `lite` = gamma lookup only. |
| `SURVEILLANCE_V4L2_CONTROLS` | `exposure_dynamic_framerate=0` | Linux only: comma-separated `v4l2-ctl -c` controls applied when a camera opens. |
| `SURVEILLANCE_MOTION_FPS` | `5.0` | Motion detection sampling rate in FPS. |
| `SURVEILLANCE_MOTION_SENSITIVITY` | `medium` | Default per-camera motion sensitivity (`low`, `medium`, `high`, `off`). |
| `SURVEILLANCE_MOTION_PREROLL_SECONDS` | `4.0` | Compressed JPEG pre-roll ring buffer duration for `motion` recording mode. |
| `SURVEILLANCE_MOTION_POSTROLL_SECONDS` | `10.0` | Post-motion recording cooldown before finalizing a clip in `motion` mode. |

### Raspberry Pi / Linux (`linux-pi` branch)

Tested on a Raspberry Pi 3B+ (Debian 13, Python 3.13) with a Logitech C922 and a NexiGo N60. Differences from Windows:

- **Passthrough pipeline.** Live view serves each camera's own MJPEG bytes with no decode or re-encode (OpenCV `CAP_PROP_CONVERT_RGB=0`). Only frames due for recording are decoded, on the recorder thread, then get night vision and the burned-in timestamp. Live view therefore has **no** burned-in timestamp or night vision; recordings do. On a Pi 3B+, decoding plus re-encoding every 720p frame for live view costs more than the frame budget.
- **Hardware H.264.** Recordings use the Pi's `h264_v4l2m2m` encoder through PyAV (bitrate-based), falling back to `libx264` automatically if it fails. Frames go through OpenCV's `BGR2YUV_I420` (NEON), about 3× faster than PyAV's `bgr24` conversion on the Pi.
- **Stable camera identity.** Cameras are discovered and opened by `/dev/v4l/by-id/...-video-index0` (stored as `device` in `config.json`), so ids and names survive `/dev/videoN` renumbering. Friendly names come from sysfs.
- **Low-light frame rate.** `exposure_dynamic_framerate=0` is applied on open; otherwise the C922 halves its frame rate in dim rooms.
- **Service.** `scripts/linux/install.sh` installs apt packages (`python3-opencv`, `python3-av`, `python3-fastapi`, `python3-uvicorn`, `v4l-utils`; no pip) and writes a systemd unit (`Restart=always`, `MemoryMax=550M`, `RequiresMountsFor` the data folder). Settings live in `eyez.env` (from `scripts/linux/eyez.env.example`). `scripts/linux/deploy.sh` (Git Bash on Windows) copies the server files to the Pi and runs `install.sh`. The Windows tray launcher (`eyez_service.py`) and `.ps1` scripts are not used.

```bash
cp scripts/linux/deploy.env.example scripts/linux/deploy.env   # set PI_HOST / PI_IP
scripts/linux/deploy.sh
ssh -L 8000:127.0.0.1:8000 <pi>   # then open http://127.0.0.1:8000
```

Measured 2026-11-24 on a Pi 3B+ **throttled to 600 MHz by under-voltage** (two cameras at 1280×720): both live feeds at 30 fps captured, recordings at 7–9 fps of the 15 fps target (each recorded frame costs ~70 ms, mostly JPEG decode), ~2 of 4 cores, ~240 MB RSS, clips ~2.8–3 MB/min per camera. Live view at 10 fps is ~11 Mbit/s per watched camera. Startup takes ~25 s (Python imports).

---

## 7. Web Dashboard Guide

1. **Top bar:** Switch between **Cameras** and **Recordings**. The drive button shows the space used and opens **Storage**: the space limit, how long to keep clips, the clip length, and **Delete expired clips**.
2. **Cameras:**
   - **Grid** shows every camera; press a picture to open that camera in **Focus**, large beside its controls, while the other streams pause to save bandwidth. The buttons above it switch camera; **Grid** goes back.
   - Labels on the picture say what is happening: **Recording** with its time, **Waiting for motion**, **Motion**, **Night vision**, or **No signal**. The red line along the bottom fills as the current clip gets longer.
   - Each camera has three switches, saved on press: **Record** (Always, Motion, Off), **Sensitivity** (Off, Low, Med, High) and **Night vision** (Auto, On, Off). Turning recording off finishes the current clip at once and files it under **Recordings**.
   - The round buttons take a snapshot, rename the camera, and go full screen. The time is always burned into the picture.
   - **Find cameras** looks for newly plugged-in webcams.
3. **Recordings:**
   - Filter by **camera**, **date**, **Motion** or **Kept**, 25 clips a page.
   - Pick a clip to load it paused, then press play. The strip under it marks where something moved, and the times beside **Motion at** play from there. Speeds are 0.5×, 1×, 2× and 4×; the arrows step to the newer or older clip, across pages.
   - **Keep** protects a clip from automatic and manual deletion (the API calls this `locked`).
   - Tick clips to delete several at once, with **Shift** for a range or **Select all** for the page. Kept clips can't be ticked.
4. **Theme:** The switch at the bottom pins light or dark in this browser; until then the page follows the device.

---

## 8. Keeping Docs in Sync

`docs/DOCUMENTATION.md` is the editable source file, and `docs/DOCUMENTATION.html` is generated deterministically from it.

```powershell
# Regenerate docs/DOCUMENTATION.html from docs/DOCUMENTATION.md
.\.venv\Scripts\python.exe scripts/sync_docs.py

# Verify both files are in sync (exits non-zero if out of sync)
.\.venv\Scripts\python.exe scripts/sync_docs.py --check
```

---

## 9. Changelog

### `v0.9.1` — 2026-12-24
- **Fix: two play buttons on phones (`static/styles.css`):** Phone browsers draw their own play button over a video. EYEz's now shows only with a mouse.

### `v0.9.0` — 2026-12-24
- **New look (`static/`, `docs/DESIGN.md`):** The dashboard uses vishnugops.com's design system, in light and dark, with plain wording. Every feature, API call and alert link works as before.
- **Direct settings:** Recording, motion sensitivity and night vision show all their options instead of a button that cycles, so changing one no longer passes through **Off**.
- **Motion strip:** The player marks where in a clip something moved, above the jump buttons.
- **Removed:** The Iosevka fonts, and **Back to grid** (the **Grid** switch does it).

### `v0.8.1` — 2026-12-13
- **Alerts link to their clip (`notify.py`, `static/app.js`, `app.py`, `storage.py`):** Motion alerts carry **Watch clip** and **Live view** buttons. Alerts go out while the clip is still recording, so the link names the camera and time; the page waits for the clip to finish and then plays it.
- **Fix: old footage in motion clips (`recorder.py`):** When encoding ran behind, the frames still waiting at the end of a motion clip became the start of the next one, followed by a freeze as long as the time between them (or a separate clip of old footage). They also crowded out live frames, losing about 5 s after the pre-roll. The backlog is now written to its own clip, and motion is tagged by when a frame was captured instead of when it was encoded.
- **Clip backup (`scripts/backup_clips.py`):** Stdlib-only script run on a second machine; pulls clips through `GET /api/recordings` and `/api/recordings/media/{id}`, verifies size, writes via `.part` + rename, validates ids before using them as paths, and applies its own age and size limits. `--report` posts the result to `POST /api/backup/report`; `notify.py` forwards it to Telegram (silently when it worked) and warns when none arrived by `NOTIFY_BACKUP_BY`.
- **Telegram alerts (`notify.py`, `scripts/linux/install_notify.sh`):** Separate stdlib-only `eyez-notify` systemd service that polls `GET /api/cameras` every 2 s. Sends a snapshot when `events_detected` rises (120 s cooldown per camera, events in between are summed into the next alert) and reports camera, EYEz, recorder, recording-off, Pi restart and under-voltage problems. Reported problems, snooze and the paired chat persist in `/var/lib/eyez-notify`. Pairing uses a one-time 6-digit code from the service log; only the paired private chat is answered. Configured in the git-ignored `scripts/linux/notify.env`; `deploy.sh --notify` deploys it without restarting EYEz.

### `v0.8.0` — 2026-12-02
- **EMA Frame-Differencing Motion Detection (`motion.py`, `camera.py`):** Added per-camera `MotionDetector` operating on `160×90` luma (`cv2.IMREAD_REDUCED_GRAYSCALE_8` DCT-scaled decode in Linux `passthrough` mode, `INTER_AREA` downscale in Windows `decode` mode) before night vision and timestamp overlay, with a two-speed EMA background model, uniform illumination/exposure jump guard, startup warmup, persistence debounce, and `low` / `medium` / `high` / `off` sensitivity presets.
- **Dual Recording Modes + Motion Tagging (`recorder.py`, `config.py`, `storage.py`, `app.py`):** Upgraded `LoopRecorder` to support `record_mode` (`always` / `motion` / `off`) with backward-compatible `recording` boolean sync. Continuous (`always`) loops tag `has_motion`, `motion_count`, `peak_motion_pct`, and `motion_events` in `*.meta.json` and upgrade thumbnails to the peak-motion frame; motion-triggered (`motion`) mode maintains a bounded compressed-JPEG pre-roll ring buffer (4s default) and post-roll cooldown (10s default) drained off the 8-slot Linux queue. Added `motion_only` filter to `GET /api/recordings` and `record_mode` / `motion_sensitivity` to `PATCH /api/cameras/{cam_id}`.
- **Motion Dashboard UX & Pi Deploy (`static/`, `scripts/linux/deploy.sh`):** Added live `MOTION` & `◎ ARMED · MOT` HUD pills, `REC:24/7 → REC:MOT → REC:OFF` and `MD:MED/HI/LOW/OFF` card buttons, `⚡ MOTION` archive filter, clip `MOT` thumbnail badges, and clickable jump-to-motion timestamp chips in the Recordings theater. Added `motion.py` to `scripts/linux/deploy.sh`.

### `v0.7.2` — 2026-12-01
- **Scroll to Video Preview on Recording Select (`static/app.js`, `static/styles.css`):** Clicking any clip row in `#clip-list` now smoothly scrolls `.theater-card` into view (`scroll-margin-block-start: 0.75rem`, respecting `prefers-reduced-motion`) whenever the video preview is off-screen, while keeping desktop layout steady when the player is already fully visible.

### `v0.7.1` — 2026-12-01
- **Server-Side Recordings Pagination (`storage.py`, `app.py`, `static/`):** Paginated `GET /api/recordings` (`page`, `page_size=25`, `selected_id`) with clamped page bounds, full filtered `total_count`/`total_bytes`, `recording_cameras`, and `selected_clip` reconciliation for externally purged clips. Added a `← PREV / PAGE XX / YY / NEXT →` footer bar, active playback preservation across page turns, cross-page theater `PREV / NEXT` stepping, request-sequence/paging guards, vanished date-filter recovery, and page-scoped bulk selection.
- **Mobile Recordings Scroll Fix (`static/styles.css`):** Disabled nested `.clip-list` scroll containment (`overflow-y: visible; overscroll-behavior: auto; scrollbar-gutter: auto; min-block-size: 0;`) inside `@container shell (max-width: 1020px)` so touch scrolling over clip rows scrolls the page cleanly on mobile browsers.

### `v0.7.0-linux` — 2026-11-24 (`linux-pi` branch)
- **Raspberry Pi / Linux support** (see *Raspberry Pi / Linux* in section 6). Windows behaviour is unchanged: every new setting defaults to the previous Windows behaviour off Linux.
- **Passthrough capture pipeline (`camera.py`):** live view serves camera MJPEG bytes untouched; only frames due for recording are decoded, on the recorder thread (`LoopRecorder.submit_jpeg` + `prepare_frame` hook).
- **Hardware H.264 (`recorder.py`):** `h264_v4l2m2m` via PyAV with automatic `libx264` fallback; OpenCV I420 conversion on Linux; configurable record FPS and queue size; recorder status reports `encoder` and `record_fps`.
- **Device-path camera discovery (`camera.py`, `config.py`):** `/dev/v4l/by-id` discovery and `CameraConfig.device`; `ConfigStore.ensure_camera_device()` assigns the lowest free `cam-N`; `v4l2-ctl` controls on open.
- **Live view frame cap (`app.py`):** `SURVEILLANCE_LIVE_FPS` limits frames per viewer (Pi default 10).
- **Night vision `lite` profile (`night_vision.py`):** gamma lookup only, for CPUs where the full pipeline costs >100 ms per 720p frame.
- **Linux deploy (`scripts/linux/`):** `install.sh`, `deploy.sh`, `eyez.env.example`, `deploy.env.example`; `.gitattributes` keeps `.sh` files LF.

### `v0.6.2` — 2026-11-24
- **Recorded Video Hover Fix:** Set `pointer-events: none` on `.video-center-overlay` (keeping `pointer-events: auto` only on `#btn-center-action` while paused) so hovering anywhere on the recorded `<video controls>` surface reveals the native bottom scrub slider and icons.
- **24/7 Watchdog & Graceful Shutdown Hardening (`eyez_service.py`, `app.py`):**
  - Added a Windows Job Object (`JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`) and `taskkill /T /F` fallback so the `.venv` shim and child `python.exe` never leak as orphans on restart or forced termination.
  - Added an authenticated loopback-only `POST /api/internal/shutdown` hook plus Uvicorn `timeout_graceful_shutdown=3` and MJPEG viewer wake-up so active `.part.mp4` recordings flush cleanly even while live browser tabs are connected.
  - Moved `SingleInstanceLock` acquisition ahead of Pillow/`pystray` imports and `setup_logging()` so the 1-minute Task Scheduler watchdog ping exits rapidly with zero `eyez.log` handle contention.
  - Normalized `0.0.0.0` / `::` bind hosts to `127.0.0.1` for local watchdog health checks and dashboard launch.
- **Storage Caching & Non-Blocking API (`storage.py`, `app.py`, `recorder.py`):**
  - Added an in-memory TTL recording index cache (invalidated on finalize, lock toggle, delete, cleanup, and `?refresh=1`) and single-pass `get_recordings_bundle()` + `bulk_delete_clips()` (pruning empty dirs once), offloading stats calls via `asyncio.to_thread`.
  - Added atomic `.tmp` + `.replace()` writes for `.meta.json`, PTS-based clip duration tracking, and same-second segment filename collision suffixing.
  - Added a Windows `ProactorEventLoop` asyncio exception filter to silence benign `WinError 10054` client disconnect tracebacks in `eyez.log`.
- **Capture & CLI Improvements (`camera.py`, `config.py`, `app.py`):**
  - Optimized `_draw_overlay()` to blend only the compact bottom-left ROI instead of copying/blending full 720p frames, and throttled idle JPEG encoding to 1 FPS when no live viewers are connected.
  - Preserved explicit CLI overrides (`--segment-seconds`, `--max-storage-gb`, `--max-days`) over saved `config.json` values.
- **Dashboard UX Fixes (`static/app.js`):**
  - Prevented 2-second polling from rebuilding the Camera filter dropdown or Focus bar when unchanged, added an in-flight guard, and paused polling/streams while the browser tab is hidden.
  - Persisted selected playback speed (`defaultPlaybackRate` + `loadedmetadata`) across clip switches and added automatic MJPEG `<img>` reconnect with backoff on stream errors or camera recovery.

### `v0.6.1` — 2026-11-24
- Added Tailscale tailnet-only HTTPS remote access (`scripts/setup_tailscale.ps1`) on dedicated port `8443` (`https://vish-homeserver.tail796df0.ts.net:8443` → `http://127.0.0.1:8000`), keeping existing port `443` Funnel routes isolated and ensuring zero local recording disruption when Tailscale pauses for Surfshark.
- Added live Tailscale online/URL status reporting to `scripts/status_eyez.ps1`.

### `v0.6.0` — 2026-11-24
- Added `eyez_service.py`: 24/7 Windows System Tray launcher & watchdog supervisor with single-instance Windows Named Mutex, automatic crash & HTTP hang recovery, `SetThreadExecutionState` PC sleep prevention (allowing monitor off), rotating logs at `C:\SurveillanceData\logs\eyez.log`, and programmatic `assets/eyez.ico` export.
- Added `scripts/install_autostart.ps1`, `scripts/uninstall_autostart.ps1`, and `scripts/status_eyez.ps1` to manage the interactive-session Windows Scheduled Task (`EYEz Surveillance`) with At-Logon startup and 1-minute auto-revive watchdog triggers.

### `v0.5.0` — 2026-11-24
- Added multi-selection checkboxes (including **Shift+Click** range selection), **SELECT ALL** (with indeterminate state), selected count indicator, and a bulk **Delete** trash-icon button to the **Recordings** archive sidebar.
- Added `POST /api/recordings/bulk-delete` in `app.py` to delete selected unlocked clips in one batch while safely skipping starred/locked clips.

### `v0.4.1` — 2026-11-24
- Fixed **Focus** mode viewport sizing in `static/styles.css` (`block-size: clamp(300px, calc(100dvb - 19.5rem), 760px)` + `overflow: clip` + `min-block-size: 0` on `<img>`) so the entire 16:9 video frame (including the bottom-left timestamp) and all card action buttons (`REC`, `NV`, `SNAP`, `RENAME`, `FULL`) fit cleanly on screen with zero clipping.
- Enforced always-on timestamps in `camera.py` and `config.py`, and removed the `TS` toggle button from camera cards.

### `v0.4.0` — 2026-11-24
- Added per-camera **Auto Night Vision** (`night_vision.py`) with `NV:AUTO / NV:ON / NV:OFF` controls persisted in `config.json`: enhances both live feeds and recorded H.264 MP4s via motion-aware temporal denoising, shadow-lift gamma LUT, and `YCrCb` luminance CLAHE with anti-flicker hysteresis.
- Added a glowing **green eye HUD icon** (`NV`) on the video viewport whenever Night Vision is actively engaged (plus `| NV` in the burned-in timestamp overlay).
- Refined the **Recordings** video center overlay: clicking Play hides the icon immediately; tapping the playing video keeps playing while revealing the Pause icon (auto-hides after 2.6s); clicking the Pause icon pauses playback; added an opaque matte-backed orange buffering spinner that cleanly masks default browser spinners.

### `v0.3.2` — 2026-11-24
- Disabled auto-selection and autoplay in the **Recordings** tab; users now select a clip from the archive list and click a YouTube-style centered tactical Play/Pause overlay to start or pause playback.
- Removed the `NVR // LOCALHOST` badge from the top header bar for a cleaner **EYEz** wordmark.

### `v0.3.1` — 2026-11-24
- Fixed `av.error.ArgumentError` (`EINVAL`) muxing crash at 30+ FPS in `recorder.py` by explicitly setting `stream.codec_context.time_base = Fraction(1, 1000)` alongside `stream.time_base` so sub-33ms frames never collide on identical `1/30` encoder ticks.
- Updated `_close_segment(discard=True)` on encode exceptions with a brief retry backoff so errors never spam 0-second broken clips.
- Clarified camera card telemetry wording (`N VIEWERS · M SAVED` instead of `WATCH · LOOPS`).

### `v0.3.0` — 2026-11-24
- Rebranded application to **EYEz** with a Batcomputer-inspired matte-black (`#070708` / `#0e0e11`) and tactical-orange (`#ff6a00`) design system and corner targeting reticles.
- Bundled `Iosevka` Latin `.woff2` font weights (`400`, `500`, `600`, `700`) under `static/fonts/` and applied `Iosevka` across the entire UI.
- Redesigned **Grid** view into a multi-column card matrix with prominent channel/camera name plates (`CH-01 // NAME`), hover `[ CLICK TO FOCUS ]` cues, one-click Focus entry on any card, and a `← BACK TO GRID` focus command bar.
- Synced `docs/DOCUMENTATION.html` styling to the EYEz matte-black & orange palette.

### `v0.2.2` — 2026-11-24
- Fixed DirectShow MJPG negotiation in `camera.py` by passing `CAP_PROP_FOURCC=MJPG`, width, height, and FPS via `cv2.VideoCapture(index, CAP_DSHOW, params)`, boosting USB 720p capture from ~7.5 FPS (`YUY2`) to ~30 FPS (`MJPG`).
- Enhanced **Focus** layout mode to expand to full theater width and show a quick camera switcher bar (`#focus-strip`) when multiple cameras are connected.

### `v0.2.1` — 2026-11-24
- Moved burned-in OpenCV timestamp overlay from top-left to bottom-left (`camera.py`) so it never overlaps the floating `LIVE` / `REC` HUD pills.
- Added global `[hidden] { display: none !important; }` rule in `static/styles.css` so turning off recording immediately hides the red `REC` badge instead of leaving it stuck at `00:00`.
- Cleared and unloaded `<video>` playback via `selectClip(null)` + `recordingPlayer.load()` when deleting recordings (including when the final clip is deleted).

### `v0.2.0` — 2026-11-24
- Added multi-camera USB auto-discovery (`CameraManager`, `Scan USB`, Windows friendly device names, persistent `config.json`).
- Added continuous 5-minute H.264 loop recording (`recorder.py` via PyAV `libx264` + `faststart` + JPEG thumbnails).
- Added structured `C:\SurveillanceData` storage layout (`storage.py`) with two-pass rolling retention (50 GB / 7 days default) and Star/Lock clip protection.
- Redesigned UI into a sleek glassmorphic two-tab dashboard (**Cameras** and **Recordings**) with Grid/Focus view, native `<dialog>` modals, playback speed controls, and HTTP range scrubbing.
- Added synchronized Markdown + standalone HTML documentation (`docs/DOCUMENTATION.md`, `docs/DOCUMENTATION.html`, `scripts/sync_docs.py`).

### `v0.1.0` — 2026-11-23
- Initial lightweight localhost FastAPI + OpenCV USB webcam streaming server (`app.py`, `camera.py`, `config.py`, `static/`).
- Added live MJPEG streaming (`/video_feed`), instant JPEG snapshot (`/snapshot`), telemetry (`/api/status`), and timestamp overlay toggle.
