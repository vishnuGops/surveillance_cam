# EYEz

**A self-hosted security camera recorder for ordinary USB webcams.** Plug in a webcam, and EYEz records it around the clock in 5-minute clips — or only when motion is detected — shows it live in your browser, and lets you watch from your phone anywhere through Tailscale. On a Raspberry Pi it can also send you a Telegram photo when something moves. It runs on a Windows PC or a Raspberry Pi, with no cloud account and no subscription.

![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)
![Windows](https://img.shields.io/badge/Windows-10%20%7C%2011-0078D6?logo=windows&logoColor=white)
![Raspberry Pi](https://img.shields.io/badge/Raspberry%20Pi-3B%2B%20and%20newer-A22846?logo=raspberrypi&logoColor=white)

![EYEz focus view](docs/images/cameras-focus.png)

<sub>All screenshots use synthetic demo footage, not a real camera feed.</sub>

---

## Contents

- [Features](#features)
- [Screenshots](#screenshots)
- [How it works](#how-it-works)
- [Motion detection](#motion-detection)
- [Quick start: Raspberry Pi](#quick-start-raspberry-pi)
- [Quick start: Windows](#quick-start-windows)
- [Watch from anywhere with Tailscale](#watch-from-anywhere-with-tailscale)
- [Telegram alerts](#telegram-alerts)
- [Status screen](#status-screen)
- [Settings](#settings)
- [Where recordings go](#where-recordings-go)
- [Troubleshooting](#troubleshooting)
- [Project layout](#project-layout)

---

## Features

| | |
|---|---|
| 🎥 **Live view** | Every camera in a grid; click one to focus it full width. Works on a phone. |
| ⏺️ **24/7 or motion recording** | Continuous 5-minute H.264 MP4 loops or motion-triggered clips with 4s pre-roll and 10s post-roll. Uses the Pi's hardware encoder on a Raspberry Pi. |
| 🗂️ **Recordings browser** | Filter by camera, date, ★ locked, or ⚡ motion; jump straight to motion timestamps; scrub, play at 0.5×–4×, download, or bulk-delete. |
| ⭐ **Protect clips** | Star a clip and it is never deleted, either automatically or by accident. |
| 🧹 **Automatic cleanup** | Keeps recordings under a size cap and an age limit (for example 40 GB / 7 days), oldest first. |
| 🌙 **Night vision** | Brightens dark scenes automatically, with hysteresis so flickering lights don't toggle it. |
| ⚡ **Motion detection** | Lightweight EMA frame-differencing detector (`low` / `medium` / `high` / `off`). Supports both 24/7 tagged loops with jump-to-motion timestamps & thumbnails and motion-triggered recording (`REC:24/7` / `REC:MOT` / `REC:OFF`) with pre-roll and post-roll. |
| 📲 **Telegram alerts** | On the Pi: a photo when there's motion and a warning when a camera or the recorder stops working. [Set it up](#telegram-alerts). |
| 🔌 **Plug and play** | Finds USB webcams on its own and remembers their names and settings across restarts. On Linux they're matched by device ID, so moving one to another USB port is fine. |
| 🔒 **Private by default** | Listens on `127.0.0.1` only. Remote access goes through your own Tailscale network, never the public internet. |
| ♻️ **Runs unattended** | Starts at boot and restarts itself if it crashes: a systemd service on the Pi, a tray app with a watchdog on Windows. |

---

## Screenshots

**Recordings:** filter by camera, date, ★ locked, or ⚡ motion, jump straight to detected motion timestamps, scrub, and star clips to keep.

![Recordings tab](docs/images/recordings.png)

<table>
  <tr>
    <td width="68%"><b>Camera grid</b>: live <code>MOTION</code> alerts, <code>◎ ARMED · MOT</code> standby, recording mode &amp; sensitivity controls per camera.<br><br><img src="docs/images/cameras-grid.png" alt="Camera grid"></td>
    <td width="32%"><b>On a phone</b><br><br><img src="docs/images/mobile.png" alt="EYEz on a phone"></td>
  </tr>
</table>

**Vault:** storage use, plus the size cap, the retention window and the clip length.

![Storage settings](docs/images/storage-settings.png)

---

## How it works

```mermaid
flowchart LR
    cam["USB webcam"] -->|MJPEG| cap["Capture thread<br/>(one per camera)"]
    cap -->|live frames| live["Live view<br/>MJPEG stream"]
    cap -->|"5 FPS (160x90 luma)"| mot["EMA motion detector<br/>+ 4s JPEG pre-roll"]
    mot -->|"motion tags / triggers"| rec["Recorder thread<br/>H.264 encode"]
    cap -->|frames to record| rec
    rec --> clips[("MP4 clips + peak thumbnails<br/>+ motion metadata")]
    clips --> ret["Cleanup<br/>size + age limits"]
    live --> api["EYEz server<br/>127.0.0.1:8000"]
    clips --> api
    api --> browser["Browser on the same machine"]
    api -.->|"local API, every 2 s"| note["eyez-notify<br/>(separate service, Pi)"]
    note -.->|"photos + warnings"| tg["Telegram"]
    api -.->|"tailscale serve :8443"| remote["Your phone / laptop<br/>on your tailnet"]
```

- Each camera has **one capture thread**, so any number of browser tabs can watch it without fighting over the device.
- Recording runs on its **own thread**, so encoding never slows down live view.
- Telegram alerts run as a **separate service** that only reads the local API, so they can't disturb recording and can still report that EYEz is down.
- On a Raspberry Pi, live view passes camera MJPEG bytes straight through and motion detection uses `libjpeg-turbo`'s 1/8th-scale DCT grayscale decode (`160×90`) at 5 FPS, keeping CPU overhead under ~0.5% per camera.
- Clips are written as `.part.mp4` and renamed when complete, so the archive never lists a half-written file, even after a power cut.

Design decisions, the full API and the changelog are in [`docs/DOCUMENTATION.md`](docs/DOCUMENTATION.md).

---

## Motion detection

Every camera runs an **EMA (exponential moving average) frame-differencing** detector (`motion.py`) at 5 FPS before night vision and the timestamp overlay, so auto night-vision switches and ticking clock text never cause false triggers.

```mermaid
flowchart LR
    idle["◎ ARMED · MOT<br/>4s compressed JPEG pre-roll"] -->|"2-frame EMA trigger<br/>(5 FPS, 160x90 luma)"| active["● REC · MOTION<br/>Flush pre-roll + encode H.264"]
    active -->|"peak motion score"| thumb["Upgrade .jpg thumbnail<br/>to peak-motion frame"]
    active -->|"10s post-roll<br/>after motion ends"| done["Save .mp4 + .meta.json<br/>with JUMP TO MOTION times"]
```

Click the **recording button** on any camera card to cycle modes (`● REC:24/7` → `◎ REC:MOT` → `REC:OFF`), and click **`MD:MED`** to cycle sensitivity (`MD:MED` → `MD:HI` → `MD:LOW` → `MD:OFF`):

| Mode | Button | What it records | Motion features |
|---|---|---|---|
| **Continuous + Tagged** *(default)* | `● REC:24/7` | Continuous 5-minute H.264 loops around the clock | Tags `has_motion` + clickable `JUMP TO MOTION` timestamps in `*.meta.json`, upgrades clip thumbnail to peak motion, live `MOTION` pill |
| **Motion-Triggered** | `◎ REC:MOT` | Waits in `◎ ARMED · MOT` standby; records only when motion triggers | Prepends **4s pre-roll** from RAM (`~8–10 MB`/cam), records until **10s post-roll** after motion stops, publishes clip immediately |
| **Off** | `REC:OFF` | No recording (live view stays active) | Live `MOTION` HUD badge still works unless sensitivity is set to `MD:OFF` |

---

## Quick start: Raspberry Pi

Best for a small always-on box. Tested on a **Raspberry Pi 3B+** running Raspberry Pi OS (Debian 13) with a Logitech C922 and a NexiGo N60.

**You need:** a Pi on your network that you can `ssh` into with a key, and a computer with `bash` (Git Bash on Windows) to deploy from.

> [!IMPORTANT]
> **Use a proper power supply** (the official 5.1 V / 2.5 A one for a Pi 3B+). Webcams draw power from the Pi, and an under-powered Pi slows down and can corrupt its SD card. Check with `vcgencmd get_throttled`; `throttled=0x0` is healthy.

```bash
git clone https://github.com/vishnuGops/surveillance_cam.git
cd surveillance_cam

cp scripts/linux/deploy.env.example scripts/linux/deploy.env
# edit deploy.env: PI_HOST = your ssh host (optionally PI_IP)

scripts/linux/deploy.sh
```

`deploy.sh` copies the server to `~/eyez` on the Pi, installs what it needs from `apt` (no pip), creates `~/eyez/eyez.env` and starts the `eyez` service. It starts again on every boot. Re-run it after pulling updates.

**Open it:**

```bash
ssh -L 8000:127.0.0.1:8000 <your-pi>     # then browse to http://localhost:8000
```

Or set up [Tailscale](#watch-from-anywhere-with-tailscale) and skip the tunnel.

**Day to day on the Pi:**

```bash
systemctl status eyez            # is it running?
journalctl -u eyez -f            # live logs
nano ~/eyez/eyez.env && sudo systemctl restart eyez   # change settings
sudo systemctl disable --now eyez                     # stop and don't start at boot
```

---

## Quick start: Windows

**You need:** Windows 10 or 11 and Python 3.11+.

```powershell
git clone https://github.com/vishnuGops/surveillance_cam.git
cd surveillance_cam
python -m venv .venv
.\.venv\Scripts\pip install -r requirements.txt

# Try it in the foreground
.\.venv\Scripts\python.exe app.py        # then browse to http://127.0.0.1:8000
```

**Run it 24/7.** This adds a tray icon and starts EYEz when you log in, restarts it if it closes or hangs, and keeps the PC from sleeping. The monitor can still turn off.

```powershell
.\scripts\install_autostart.ps1     # install and start
.\scripts\status_eyez.ps1           # health, logs and Tailscale URL
.\scripts\uninstall_autostart.ps1   # stop and remove
```

It runs in your logged-in session rather than as a Windows service, because Windows often blocks webcam access for background services.

---

## Watch from anywhere with Tailscale

EYEz has no login of its own, so it only listens on the machine itself. To watch from your phone or laptop, publish it to your own [Tailscale](https://tailscale.com) network. Only your devices can reach it, and it gets a real HTTPS certificate.

**Raspberry Pi:**

```bash
curl -fsSL https://tailscale.com/install.sh | sh
sudo tailscale up                                            # approve the login link
sudo tailscale serve --bg --https=8443 http://127.0.0.1:8000
```

**Windows:** install Tailscale, then run `.\scripts\setup_tailscale.ps1`.

Then open `https://<machine-name>.<your-tailnet>.ts.net:8443` on any device signed in to your tailnet.

> [!TIP]
> In the Tailscale admin console, turn on **Disable key expiry** for the camera machine so it stays connected without a periodic re-login. Live view uses about **14 Mbit/s** per camera you're watching, which adds up on mobile data.

`tailscale serve` (not `funnel`) keeps it **tailnet-only**. Remove it with `tailscale serve --https=8443 off`.

---

## Telegram alerts

On a Raspberry Pi, EYEz can message you when something happens:

- **Motion:** a photo with the time and a **Watch clip** button, at most one every 2 minutes per camera. Motion in between is added to the next alert.
- **Problems:** camera offline, EYEz not responding, recording failing or switched off, Pi restarted, weak power supply. Outages are sent once when they start and once when they end.
- **Buttons:** Photo now, Status, Snooze 1 hour, Until morning, Alerts on. Snooze only pauses motion alerts.

Set it up:

1. In Telegram, message **@BotFather**, send `/newbot`, and pick a name.
2. `cp scripts/linux/notify.env.example scripts/linux/notify.env` and paste the token into it. The file is git-ignored.
3. Run `scripts/linux/deploy.sh --notify`. EYEz keeps recording while this installs.
4. Open your bot, press **Start**, and send it the 6-digit code the deploy printed. The bot then only answers you.

Photos go through Telegram's servers, and bot chats are not end-to-end encrypted. The alerts run as a separate
service (`eyez-notify`), so they cannot disturb recording. They cannot tell you that the Pi itself lost power or
Wi-Fi. Stop them with `sudo systemctl disable --now eyez-notify`.

| Setting in `notify.env` | Default | What it does |
|---|---|---|
| `TELEGRAM_BOT_TOKEN` | | The token from @BotFather. Required, and secret |
| `EYEZ_PUBLIC_URL` | | Address behind the **Watch clip** and **Live view** buttons, such as your Tailscale URL |
| `NOTIFY_COOLDOWN_SECONDS` | `120` | Least time between motion alerts per camera |
| `NOTIFY_BACKUP_BY` | | Time such as `04:30`: warn if no [clip backup](#copy-clips-to-another-computer) has reported by then |

---

## Status screen

If your Pi has a 3.5" SPI touchscreen, [Glance](https://github.com/vishnuGops/glance/tree/main/pi#surveillance-panel)
can show a clock, the weather and EYEz's status on it. A red screen takes over when a camera or EYEz goes down.

![Status screens: clock, weather, recording, camera down, and the night colours](docs/images/status-screen.png)

---

## Settings

Most day-to-day settings (storage cap, retention, clip length, camera names, night vision, recording mode, and motion sensitivity) are changed **in the web UI** and saved to `config.json`. The environment variables below set the defaults. On the Pi they go in `~/eyez/eyez.env`; on Windows they can also be passed as `app.py` flags (`--max-storage-gb`, `--max-days`, `--segment-seconds`, `--port`, ...).

| Variable | Windows default | Pi default | What it does |
|---|---|---|---|
| `SURVEILLANCE_DATA_DIR` | `C:\SurveillanceData` | `~/eyez-data` | Where recordings, snapshots and `config.json` live |
| `SURVEILLANCE_MAX_STORAGE_GB` | `50` | `10` | Size cap for recordings (`0` = no cap) |
| `SURVEILLANCE_MAX_RETENTION_DAYS` | `7` | `7` | Delete clips older than this (`0` = keep until the size cap) |
| `SURVEILLANCE_SEGMENT_SECONDS` | `300` | `300` | Length of each clip |
| `SURVEILLANCE_WIDTH` / `HEIGHT` / `FPS` | `1280` / `720` / `30` | same | What the camera is asked to capture |
| `SURVEILLANCE_RECORD_FPS` | every frame | `15` | Frames per second written to recordings |
| `SURVEILLANCE_LIVE_FPS` | every frame | `10` | Frames per second sent to each live viewer |
| `SURVEILLANCE_HW_BITRATE_KBPS` | n/a | `1200` | Pi hardware encoder bitrate |
| `SURVEILLANCE_NIGHT_VISION` | `full` | `lite` | Night vision strength (`lite` is cheaper on CPU) |
| `SURVEILLANCE_MOTION_FPS` | `5` | `5` | Motion analysis sample rate (FPS) |
| `SURVEILLANCE_MOTION_SENSITIVITY` | `medium` | `medium` | Default motion sensitivity (`low`, `medium`, `high`, `off`) |
| `SURVEILLANCE_MOTION_PREROLL_SECONDS` | `4` | `4` | Pre-roll ring buffer (seconds) for motion-triggered recording |
| `SURVEILLANCE_MOTION_POSTROLL_SECONDS` | `10` | `10` | Post-motion cooldown (seconds) before closing a motion clip |
| `SURVEILLANCE_HOST` / `PORT` | `127.0.0.1` / `8000` | same | Where the server listens. Keep it on `127.0.0.1` |

<details>
<summary><b>How much disk space do I need?</b></summary>

It depends on how much the scene moves. On a Pi at the defaults, a mostly still room measured about **340 kbit/s ≈ 3.7 GB per camera per day**; a busy scene can approach the 1200 kbit/s cap (≈ 13 GB per day). The size cap and the age limit both apply, whichever is hit first, and starred clips are never removed. On a Pi, a USB drive for `SURVEILLANCE_DATA_DIR` saves wear on the SD card.

</details>

The full list (including `SURVEILLANCE_PIPELINE`, `SURVEILLANCE_ENCODER` and `SURVEILLANCE_V4L2_CONTROLS`) is in [`docs/DOCUMENTATION.md`](docs/DOCUMENTATION.md#6-configuration-environment-variables--cli).

---

## Where recordings go

```text
<data dir>/
├── config.json                    # settings and cameras (edited from the web UI)
├── snapshots/                     # stills saved with SNAP
├── logs/                          # Windows only: eyez.log
└── recordings/
    └── cam-0/
        └── 2026-11-30/
            ├── 09-20-00.mp4       # 5-minute clip, plays in any browser
            ├── 09-20-00.jpg       # thumbnail (peak-motion frame when motion occurs)
            └── 09-20-00.meta.json # times, size, motion timestamps, starred or not
```

### Copy clips to another computer

`scripts/backup_clips.py` keeps a second copy of your clips, so a stolen camera machine or a dead SD card doesn't take
them all. Run it on the **other** computer (Python 3.11+, nothing to install), on a schedule such as once a night:

```bash
python backup_clips.py --url https://<machine-name>.<your-tailnet>.ts.net:8443 --dest /path/to/EYEz --days 30 --max-gb 100
```

That computer fetches the clips, so the camera machine never holds a password for it. Clips already copied are skipped,
and copies past the age or size limit are deleted, oldest first. Deleting a clip in EYEz does not delete its copy, and
starred clips are not exempt from the limits.

Add `--report` and it tells EYEz how it went. With [Telegram alerts](#telegram-alerts) set up, you get a silent message
when it worked and a normal one when clips failed. Set `NOTIFY_BACKUP_BY` to also hear when no report arrived at all.

---

## Troubleshooting

| Problem | What to check |
|---|---|
| **Camera not listed** | Click **SCAN USB**. On the Pi, check `ls /dev/v4l/by-id/` and that the user is in the `video` group (`install.sh` adds it; log in again after). |
| **Page shows 502 right after a reboot** | EYEz is still starting. It takes about a minute on a Pi 3B+, so refresh shortly. |
| **Pi is slow, drops frames or corrupts its SD card** | Almost always power. `vcgencmd get_throttled` should say `0x0`; use the official supply and a short, thick cable, or a powered USB hub for the cameras. |
| **Low frame rate in a dark room** | Many webcams slow down in low light. On Linux EYEz turns that off (`exposure_dynamic_framerate=0`); on Windows, more light helps. |
| **Recordings won't play** | Only finished clips are listed. The current clip appears when its 5 minutes are up or when recording is turned off. |
| **Can't reach it from my phone** | Make sure Tailscale is on, on the phone, and use `https://…:8443`. `tailscale serve status` on the camera machine shows the route. |
| **No Telegram alerts** | Tap **Status** in the chat: motion alerts may be snoozed. No answer at all: `journalctl -u eyez-notify -n 20` on the Pi. |
| **Too many motion alerts** | Click `MD:MED` on the camera card to lower its sensitivity, or raise `NOTIFY_COOLDOWN_SECONDS` and run `deploy.sh --notify` again. |

---

## Project layout

| Path | What it is |
|---|---|
| `app.py` | FastAPI server: live streams, recordings, storage API, and the CLI |
| `camera.py` | Finds webcams and runs one capture thread per camera |
| `recorder.py` | Encodes frames into rotating H.264 MP4 clips and thumbnails |
| `storage.py` | File layout, the clip index, starring, and cleanup |
| `night_vision.py` | Low-light enhancement |
| `motion.py` | Lightweight EMA frame-differencing motion detector |
| `notify.py` | Telegram alerts (its own service on the Pi) |
| `config.py` | Settings and `config.json` |
| `static/` | The web dashboard (plain HTML/CSS/JS, bundled Iosevka font) |
| `eyez_service.py` | Windows tray app and watchdog |
| `scripts/backup_clips.py` | Copies clips to another computer, run from there |
| `scripts/*.ps1` | Windows autostart, status and Tailscale setup |
| `scripts/linux/` | Raspberry Pi / Linux deploy and install |
| `tests/` | Tests: `python -m pytest tests` |
| `docs/` | Full documentation (`DOCUMENTATION.md`, plus an HTML copy built with `scripts/sync_docs.py`) |
