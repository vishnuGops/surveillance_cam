"""EYEz Telegram alerts: motion photos and health warnings, with a few chat buttons.

Runs as its own service (eyez-notify) beside EYEz and only talks to EYEz's local HTTP API, so it
cannot disturb recording and can still say so when EYEz itself is down. Standard library only.

Settings come from the environment (notify.env, see scripts/linux/notify.env.example):
  TELEGRAM_BOT_TOKEN        from @BotFather
  EYEZ_URL                  local EYEz address (default http://127.0.0.1:8000)
  EYEZ_PUBLIC_URL           optional address for the buttons under alerts, e.g. the Tailscale one
  NOTIFY_COOLDOWN_SECONDS   least time between motion alerts per camera (default 120)
  NOTIFY_BACKUP_BY          optional HH:MM; warn when no clip backup has reported by then

Pairing: until a chat is paired, the service logs a 6-digit code. The first private chat that sends
the bot that code becomes its owner; everyone else is ignored from then on.
"""

from __future__ import annotations

from collections import deque
from datetime import datetime, time as day_time, timedelta
import hmac
import json
import logging
import os
from pathlib import Path
import secrets
import subprocess
import sys
import threading
import time
from typing import Any, Callable
import urllib.error
import urllib.parse
import urllib.request

log = logging.getLogger("notify")

POLL_SECONDS = 2.0
# How long something must be wrong before it is worth a message.
EYEZ_GRACE = 90.0  # EYEz takes up to a minute to start on a Pi 3B+
CAMERA_GRACE = 30.0
RECORDER_GRACE = 60.0
OFF_GRACE = 20.0  # the web UI's REC button passes through OFF on its way to another mode
POWER_EVERY = 24 * 3600.0
MORNING_HOUR = 7
BACKUP_WINDOW = timedelta(hours=6)  # a report this long before NOTIFY_BACKUP_BY still counts
PAIR_ATTEMPTS = 5
COMMAND_MAX_AGE = 120  # ignore commands sent while the service was not running

PHOTO, STATUS, SNOOZE, MORNING, RESUME = (
    "📷 Photo now",
    "ℹ️ Status",
    "😴 Snooze 1 hour",
    "🌅 Until morning",
    "🔔 Alerts on",
)
COMMANDS = {
    "/photo": PHOTO,
    "/status": STATUS,
    "/snooze": SNOOZE,
    "/morning": MORNING,
    "/on": RESUME,
}
KEYBOARD = {
    "keyboard": [[PHOTO, STATUS], [SNOOZE, MORNING], [RESUME]],
    "resize_keyboard": True,
    "is_persistent": True,
}


# --- Words ---------------------------------------------------------------------


def clock(t: datetime) -> str:
    return f"{t.hour % 12 or 12}:{t.minute:02d} {'AM' if t.hour < 12 else 'PM'}"


def lasted(seconds: float) -> str:
    m = int(seconds // 60)
    if m < 1:
        return "under a minute"
    return f"{m} min" if m < 60 else f"{m // 60} h {m % 60} min"


# --- State that survives restarts ----------------------------------------------


class State:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.lock = threading.RLock()
        self.data: dict[str, Any] = {}
        try:
            loaded = json.loads(path.read_text("utf-8"))
            if isinstance(loaded, dict):
                self.data = loaded
        except FileNotFoundError:
            pass
        except (OSError, ValueError) as e:
            log.warning("state file unreadable, starting fresh: %s", e)

    def get(self, key: str, default: Any = None) -> Any:
        with self.lock:
            return self.data.get(key, default)

    def set(self, **values: Any) -> None:
        with self.lock:
            self.data.update(values)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.data), "utf-8")
            os.replace(tmp, self.path)


# --- Telegram ------------------------------------------------------------------


class TelegramError(Exception):
    def __init__(self, code: int, text: str, retry_after: float = 0) -> None:
        super().__init__(f"{code} {text}")
        self.code, self.retry_after = code, retry_after


class Telegram:
    """The few Bot API calls needed. The token is in every URL, so URLs are never logged."""

    def __init__(self, token: str, base: str = "https://api.telegram.org") -> None:
        self._root = f"{base}/bot{token}/"

    def call(
        self,
        method: str,
        photo: bytes | None = None,
        http_timeout: float = 30,
        **params: Any,
    ) -> Any:
        fields = {
            k: v if isinstance(v, str) else json.dumps(v)
            for k, v in params.items()
            if v is not None
        }
        if photo is None:
            body = urllib.parse.urlencode(fields).encode()
            ctype = "application/x-www-form-urlencoded"
        else:
            mark = secrets.token_hex(16)
            parts = [
                f'--{mark}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode()
                for k, v in fields.items()
            ]
            parts.append(
                (
                    f'--{mark}\r\nContent-Disposition: form-data; name="photo"; '
                    'filename="eyez.jpg"\r\nContent-Type: image/jpeg\r\n\r\n'
                ).encode()
                + photo
                + f"\r\n--{mark}--\r\n".encode()
            )
            body, ctype = b"".join(parts), f"multipart/form-data; boundary={mark}"
        req = urllib.request.Request(
            self._root + method, data=body, headers={"Content-Type": ctype}
        )
        try:
            with urllib.request.urlopen(req, timeout=http_timeout) as r:
                return json.load(r)["result"]
        except urllib.error.HTTPError as e:
            try:
                d = json.load(e)
            except ValueError:
                d = {}
            raise TelegramError(
                e.code,
                d.get("description", "error"),
                d.get("parameters", {}).get("retry_after", 0),
            ) from None


class Outbox:
    """Sends in order from its own thread and retries, so alerts arrive late rather than never."""

    def __init__(self, api: Telegram, state: State, public_url: str) -> None:
        self.api, self.state = api, state
        self.public_url = public_url.rstrip("/")
        # Photos are ~200 KB each, so a long outage keeps only the newest messages.
        self.items: deque[tuple[str, bytes | None, bool, str | None]] = deque(maxlen=40)
        self.ready = threading.Condition()

    def add(
        self,
        text: str,
        photo: bytes | None = None,
        silent: bool = False,
        clip: str | None = None,
    ) -> None:
        """clip: query string that makes the EYEz page play the clip this is about."""
        with self.ready:
            self.items.append((text, photo, silent, clip))
            self.ready.notify()

    def _buttons(self, clip: str | None) -> dict[str, Any] | None:
        if not self.public_url:
            return None
        row = [{"text": "Live view" if clip else "Open EYEz", "url": self.public_url}]
        if clip:
            row.insert(0, {"text": "▶️ Watch clip", "url": f"{self.public_url}/?{clip}"})
        return {"inline_keyboard": [row]}

    def _deliver(
        self, text: str, photo: bytes | None, silent: bool, clip: str | None
    ) -> None:
        chat = self.state.get("chat_id")
        if photo:
            self.api.call(
                "sendPhoto",
                photo=photo,
                chat_id=chat,
                caption=text,
                reply_markup=self._buttons(clip),
            )
        else:
            self.api.call(
                "sendMessage",
                chat_id=chat,
                text=text,
                # A clip link matters more here than the keyboard, which stays up anyway.
                reply_markup=(clip and self._buttons(clip)) or KEYBOARD,
                disable_notification=silent or None,
            )

    def run(self) -> None:
        wait = 2.0
        while True:
            with self.ready:
                while not self.items:
                    self.ready.wait()
                item = self.items[0]
            done = True
            try:
                self._deliver(*item)
            except TelegramError as e:
                log.warning("telegram refused a message: %s", e)
                done = e.code in (400, 413)  # never acceptable; anything else may clear up
                wait = max(wait, e.retry_after)
            except Exception as e:  # no network, timeout
                log.warning("telegram unreachable: %s", type(e).__name__)
                done = False
            if done:
                wait = 2.0
                with self.ready:
                    if self.items and self.items[0] is item:
                        self.items.popleft()
            else:
                time.sleep(wait)
                wait = min(wait * 2, 60.0)


# --- What is worth an alert ----------------------------------------------------


class Watcher:
    """Turns successive /api/cameras answers into messages. Durations use the monotonic clock."""

    def __init__(
        self,
        state: State,
        send: Callable[..., None],
        snapshot: Callable[[str], bytes | None],
        cooldown: float = 120.0,
        backup_by: day_time | None = None,
    ) -> None:
        self.state, self.send, self.snapshot = state, send, snapshot
        self.cooldown, self.backup_by = cooldown, backup_by
        self.since: dict[str, float] = {}  # problem -> when it was first seen
        self.counts: dict[str, int] = {}  # camera -> events_detected last seen
        self.pending: dict[str, dict[str, Any]] = {}
        self.last_alert: dict[str, float] = {}

    def snoozed(self, now: datetime) -> bool:
        return now.timestamp() < self.state.get("snooze_until", 0)

    def _problem(
        self,
        key: str,
        wrong: bool,
        grace: float,
        mono: float,
        now: datetime,
        bad: str,
        good: str,
    ) -> None:
        """Report once when it has lasted, once when it is over, also across restarts."""
        reported = self.state.get("problems", {})
        if not wrong:
            self.since.pop(key, None)
            if key in reported:
                self.state.set(problems={k: v for k, v in reported.items() if k != key})
                self.send(f"✅ {good} (after {lasted(now.timestamp() - reported[key])})")
            return
        first = self.since.setdefault(key, mono)
        if key not in reported and mono - first >= grace:
            start = now - timedelta(seconds=mono - first)
            self.state.set(problems={**reported, key: start.timestamp()})
            self.send(f"{bad}\nSince {clock(start)}")

    def observe(self, data: dict[str, Any] | None, mono: float, now: datetime) -> None:
        """data: the parsed /api/cameras answer, or None when EYEz did not answer."""
        self._problem(
            "eyez",
            data is None,
            EYEZ_GRACE,
            mono,
            now,
            "🔴 EYEz is not responding, so nothing is being recorded",
            "EYEz is running again",
        )
        if data is None:
            return
        keys = {"eyez"}
        for c in data["cameras"]:
            if not c["enabled"]:
                continue
            cid, name, rec = c["id"], c["name"], c["recording"]
            keys |= {f"{kind}:{cid}" for kind in ("camera", "recorder", "off")}
            self._problem(
                f"camera:{cid}",
                not c["online"],
                CAMERA_GRACE,
                mono,
                now,
                f"🔴 {name}: camera is offline",
                f"{name}: camera is back online",
            )
            if c["online"]:  # an offline camera says nothing about its recorder
                off = rec["mode"] == "off"
                failing = not off and bool(
                    rec.get("error") or not (rec["active"] or rec["standby"])
                )
                self._problem(
                    f"recorder:{cid}",
                    failing,
                    RECORDER_GRACE,
                    mono,
                    now,
                    f"🔴 {name}: recording is failing",
                    f"{name}: recording works again",
                )
                self._problem(
                    f"off:{cid}",
                    off,
                    OFF_GRACE,
                    mono,
                    now,
                    f"🟠 {name}: recording is switched off",
                    f"{name}: recording is on again",
                )
            count = c["motion"].get("events_detected", 0)
            self._motion(cid, name, count, rec["mode"] != "off", mono, now)
        reported = self.state.get("problems", {})
        if set(reported) - keys:  # camera removed or disabled
            self.state.set(problems={k: v for k, v in reported.items() if k in keys})
        self.since = {k: v for k, v in self.since.items() if k in keys}

    def _motion(
        self, cid: str, name: str, count: int, recorded: bool, mono: float, now: datetime
    ) -> None:
        before = self.counts.get(cid)
        self.counts[cid] = count
        if before is None:
            new = 0
        else:
            new = count - before if count >= before else count  # restarts with EYEz
        if self.snoozed(now):
            self.pending.pop(cid, None)
            return
        if new:
            p = self.pending.setdefault(cid, {"events": 0, "first": now})
            # Take the photo now, even if the alert has to wait for the cooldown.
            p.update(
                events=p["events"] + new,
                last=now,
                photo=self.snapshot(cid) or p.get("photo"),
            )
        p = self.pending.get(cid)
        if p and mono - self.last_alert.get(cid, float("-inf")) >= self.cooldown:
            del self.pending[cid]
            self.last_alert[cid] = mono
            text = f"🏃 {name}: motion at {clock(p['last'])}"
            if p["events"] > 1:
                text += f"\n{p['events']} times since {clock(p['first'])}"
            # The clip is still being recorded, so link to the moment, not to a file.
            at = p["last"].isoformat(timespec="seconds")
            clip = urllib.parse.urlencode({"camera": cid, "at": at}) if recorded else None
            self.send(text, p["photo"], clip=clip)

    def machine(self, boot: str | None, throttled: int | None, now: datetime) -> None:
        """Pi restarts and low power. Low power comes and goes, so at most one message a day."""
        if boot and boot != self.state.get("boot_id"):
            known = self.state.get("boot_id")
            self.state.set(boot_id=boot, power_seen=False)
            if known:
                self.send("🔄 The Pi restarted")
        if not throttled:
            return
        seen = self.state.get("power_seen", False)
        low_now, low_since_boot = throttled & 0x1, throttled & 0x10000
        if not (low_now or (low_since_boot and not seen)):
            return
        if now.timestamp() - self.state.get("power_at", 0) >= POWER_EVERY:
            self.state.set(power_seen=True, power_at=now.timestamp())
            self.send(
                "⚡ The Pi's power supply is too weak: its voltage dropped. "
                "That can disconnect the camera or damage the SD card."
            )
        elif not seen:
            self.state.set(power_seen=True)


    def backup(self, report: dict[str, Any] | None, now: datetime) -> None:
        """Pass on each new backup report, and say so when one is overdue.

        Call only when EYEz answered; report is None when there has never been one.
        """
        if report and report["received_at"] != self.state.get("backup_seen"):
            self.state.set(backup_seen=report["received_at"])
            copied, failed = report.get("copied", 0), report.get("failed", 0)
            if report.get("error"):
                self.send(f"🔴 Backup failed: {report['error']}")
            elif failed:
                self.send(f"🟠 Backup incomplete: {copied} copied, {failed} failed")
            else:
                new = f"{copied} clip{'' if copied == 1 else 's'} copied" if copied else "no new clips"
                self.send(f"✅ Backup done: {new}", silent=True)
        if self.backup_by is None:
            return
        today = now.date().isoformat()
        checked = self.state.get("backup_checked")
        if checked is None:  # just switched on: the first night it can judge is the next one
            self.state.set(backup_checked=today)
            return
        due = datetime.combine(now.date(), self.backup_by)
        if checked == today or now < due:
            return
        self.state.set(backup_checked=today)
        if not report or datetime.fromisoformat(report["received_at"]) < due - BACKUP_WINDOW:
            self.send("🔴 No backup last night: the other computer didn't report in")


# --- EYEz ----------------------------------------------------------------------


class Eyez:
    def __init__(self, url: str) -> None:
        self.url = url.rstrip("/")

    def _get(self, path: str) -> bytes | None:
        try:
            with urllib.request.urlopen(self.url + path, timeout=8) as r:
                return r.read()
        except OSError:  # includes URLError, HTTPError and timeouts
            return None

    def cameras(self) -> dict[str, Any] | None:
        raw = self._get("/api/cameras")
        return json.loads(raw) if raw else None

    def backup(self) -> tuple[bool, dict[str, Any] | None]:
        """(did EYEz answer, last backup report if any)"""
        raw = self._get("/api/backup/report")
        return (True, json.loads(raw)["report"]) if raw else (False, None)

    def snapshot(self, cam_id: str) -> bytes | None:
        return self._get(f"/api/cameras/{urllib.parse.quote(cam_id)}/snapshot")


# --- Chat ----------------------------------------------------------------------


class Chat:
    def __init__(self, state: State, outbox: Outbox, eyez: Eyez) -> None:
        self.state, self.outbox, self.eyez = state, outbox, eyez
        self.code = "" if state.get("chat_id") else f"{secrets.randbelow(10**6):06d}"
        self.attempts = 0

    def handle(self, update: dict[str, Any], now: datetime) -> None:
        m = update.get("message") or {}
        chat, text = m.get("chat") or {}, (m.get("text") or "").strip()
        if not text or chat.get("type") != "private":
            return
        owner = self.state.get("chat_id")
        if owner is None:
            self._pair(chat["id"], text)
        elif chat["id"] == owner and now.timestamp() - m["date"] <= COMMAND_MAX_AGE:
            self._command(COMMANDS.get(text.lower(), text), now)

    def _pair(self, chat_id: int, text: str) -> None:
        if self.attempts >= PAIR_ATTEMPTS or text.startswith("/"):
            return
        if not hmac.compare_digest(text.encode(), self.code.encode()):
            self.attempts += 1
            if self.attempts >= PAIR_ATTEMPTS:
                log.warning("too many wrong pairing codes; restart the service to retry")
            return
        self.state.set(chat_id=chat_id)
        log.info("paired")
        self.outbox.add(
            "✅ Connected. You'll get a photo when a camera sees motion, and a warning "
            "when something stops working. Snooze only pauses the motion alerts."
        )

    def _command(self, text: str, now: datetime) -> None:
        if text == PHOTO:
            data = self.eyez.cameras()
            cams = [c for c in data["cameras"] if c["enabled"]] if data else []
            if not cams:
                self.outbox.add(
                    "No cameras in use." if data else "🔴 EYEz is not responding."
                )
            for c in cams:
                jpeg = self.eyez.snapshot(c["id"]) if c["online"] else None
                self.outbox.add(
                    f"{c['name']} at {clock(now)}"
                    if jpeg
                    else f"🔴 {c['name']}: no picture, the camera is offline",
                    jpeg,
                )
        elif text in (SNOOZE, MORNING):
            until = now + timedelta(hours=1)
            if text == MORNING:
                until = now.replace(hour=MORNING_HOUR, minute=0, second=0, microsecond=0)
                if until <= now:
                    until += timedelta(days=1)
            self.state.set(snooze_until=until.timestamp())
            self.outbox.add(f"😴 Motion alerts are off until {clock(until)}.")
        elif text == RESUME:
            self.state.set(snooze_until=0)
            self.outbox.add("🔔 Motion alerts are on.")
        else:  # Status, and anything it does not know
            self.outbox.add(self.status(now))

    def status(self, now: datetime) -> str:
        data = self.eyez.cameras()
        if data is None:
            return "🔴 EYEz is not responding."
        lines = []
        for c in data["cameras"]:
            rec = c["recording"]
            if not c["enabled"]:
                what = "⚪ disabled"
            elif not c["online"]:
                what = "🔴 offline"
            elif rec["mode"] == "off":
                what = "🟠 online, recording off"
            elif rec.get("error") or not (rec["active"] or rec["standby"]):
                what = "🔴 online, not recording"
            else:
                what = "🟢 recording" if rec["active"] else "🟢 watching for motion"
            lines.append(f"{c['name']}: {what}")
            last = c["motion"].get("last_motion_at")
            if last:
                t = datetime.fromisoformat(last)
                day = "" if t.date() == now.date() else f"{t:%a} "
                lines.append(f"Last motion: {day}{clock(t)}")
        st = data["storage"]
        used = st["recordings_bytes"] / 1024**3
        lines.append(f"Storage: {used:.0f} of {st['max_storage_gb']:.0f} GB")
        _, report = self.eyez.backup()
        if report:
            good = report.get("last_success_at")
            if good:
                t = datetime.fromisoformat(good)
                good = f"{t:%a} {clock(t)}"
            lines.append(f"Last good backup: {good or 'none yet'}")
        until = self.state.get("snooze_until", 0)
        lines.append(
            f"Motion alerts: off until {clock(datetime.fromtimestamp(until))}"
            if now.timestamp() < until
            else "Motion alerts: on"
        )
        return "\n".join(lines)


# --- Running -------------------------------------------------------------------


def boot_id() -> str | None:
    try:
        return Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    except OSError:
        return None


def throttled() -> int | None:
    """Pi firmware flags: bit 0 under-voltage now, bit 16 since boot. None when not on a Pi."""
    try:
        out = subprocess.run(
            ["vcgencmd", "get_throttled"], capture_output=True, text=True, timeout=5
        ).stdout
        return int(out.strip().split("=")[1], 16)
    except (OSError, ValueError, IndexError, subprocess.SubprocessError):
        return None


def listen(api: Telegram, chat: Chat) -> None:
    offset = None
    while True:
        try:
            # Telegram holds each request open until a message arrives, up to 50 s.
            updates = api.call(
                "getUpdates",
                http_timeout=65,
                timeout=50,
                offset=offset,
                allowed_updates=["message"],
            )
            for u in updates:
                offset = u["update_id"] + 1
                try:
                    chat.handle(u, datetime.now())
                except Exception:
                    log.exception("message")
        except TelegramError as e:
            hint = " (is TELEGRAM_BOT_TOKEN right?)" if e.code in (401, 404) else ""
            log.warning("telegram: %s%s", e, hint)
            time.sleep(max(30, e.retry_after))
        except Exception as e:
            log.warning("telegram unreachable: %s", type(e).__name__)
            time.sleep(10)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    if not token:
        sys.exit("TELEGRAM_BOT_TOKEN is not set (see notify.env)")
    state = State(Path(os.environ.get("STATE_DIRECTORY", ".")) / "notify-state.json")
    api = Telegram(token)
    eyez = Eyez(os.environ.get("EYEZ_URL", "http://127.0.0.1:8000"))
    outbox = Outbox(api, state, os.environ.get("EYEZ_PUBLIC_URL", "").strip())
    cooldown = float(os.environ.get("NOTIFY_COOLDOWN_SECONDS", "120"))
    by = os.environ.get("NOTIFY_BACKUP_BY", "").strip()
    watcher = Watcher(
        state,
        outbox.add,
        eyez.snapshot,
        cooldown,
        day_time.fromisoformat(by) if by else None,
    )
    chat = Chat(state, outbox, eyez)
    threading.Thread(target=listen, args=(api, chat), name="listen", daemon=True).start()
    if state.get("chat_id") is None:
        log.info("not paired yet: send this code to your bot in Telegram: %s", chat.code)
        while state.get("chat_id") is None:
            time.sleep(1)
    threading.Thread(target=outbox.run, name="outbox", daemon=True).start()
    log.info("watching %s", eyez.url)
    checked = float("-inf")
    while True:
        mono = time.monotonic()
        try:
            watcher.observe(eyez.cameras(), mono, datetime.now())
            if mono - checked >= 30:
                checked = mono
                watcher.machine(boot_id(), throttled(), datetime.now())
                answered, report = eyez.backup()
                if answered:
                    watcher.backup(report, datetime.now())
        except Exception:  # an answer we cannot read must not stop the alerts
            log.exception("check")
        time.sleep(max(0.0, POLL_SECONDS - (time.monotonic() - mono)))


if __name__ == "__main__":
    main()
