"""Telegram alerts: what is sent, when, and to whom. No network except a local fake Telegram."""

from __future__ import annotations

from datetime import datetime, time, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import threading

import pytest

import notify

T0 = datetime(2026, 12, 13, 11, 0)


def answer(
    events=0,
    online=True,
    mode="motion",
    active=False,
    standby=True,
    error=None,
    enabled=True,
):
    return {
        "cameras": [
            {
                "id": "cam-0",
                "name": "Front door",
                "enabled": enabled,
                "online": online,
                "motion": {
                    "events_detected": events,
                    "last_motion_at": "2026-12-13T10:50:00",
                },
                "recording": {
                    "mode": mode,
                    "active": active,
                    "standby": standby,
                    "error": error,
                },
            }
        ],
        "storage": {"recordings_bytes": 5 * 1024**3, "max_storage_gb": 40},
    }


OFF = {"mode": "off", "standby": False}


class Rig:
    def __init__(self, tmp_path):
        self.sent = []
        self.path = tmp_path / "s.json"
        self.shots = 0
        self.restart()

    def restart(self):
        self.state = notify.State(self.path)
        self.w = notify.Watcher(
            self.state, self.send, self.snap, 120, time(4, 30)
        )
        self.silent = []
        self.clips = []

    def send(self, text, photo=None, silent=False, clip=None):
        self.sent.append((text, photo))
        self.clips.append(clip)
        self.silent.append(silent)

    def snap(self, _cam):
        self.shots += 1
        return b"jpeg%d" % self.shots

    def see(self, at, data):
        before = len(self.sent)
        self.w.observe(data, at, T0 + timedelta(seconds=at))
        return self.sent[before:]


@pytest.fixture
def rig(tmp_path):
    return Rig(tmp_path)


def test_motion_from_before_start_is_not_reported(rig):
    assert rig.see(0, answer(events=7)) == []
    assert rig.see(2, answer(events=8)) == [
        ("🏃 Front door: motion at 11:00 AM", b"jpeg1")
    ]


def test_motion_during_cooldown_is_summed_up_after_it(rig):
    rig.see(0, answer())
    rig.see(60, answer(events=1))
    assert rig.see(70, answer(events=2)) == []
    assert rig.see(120, answer(events=4)) == []
    assert rig.see(179, answer(events=4)) == []
    assert rig.see(180, answer(events=4)) == [
        ("🏃 Front door: motion at 11:02 AM\n3 times since 11:01 AM", b"jpeg3")
    ]
    assert rig.see(600, answer(events=4)) == []


def test_motion_links_to_its_clip_only_when_recording(rig):
    rig.see(0, answer())
    rig.see(2, answer(events=1))
    assert rig.clips == ["camera=cam-0&at=2026-12-13T11%3A00%3A02"]
    rig.see(200, answer(events=2, **OFF))
    assert rig.clips[-1] is None


def test_counter_restarts_with_eyez(rig):
    rig.see(0, answer(events=50))
    assert len(rig.see(2, answer(events=1))) == 1


def test_snooze_stops_motion_but_not_problems(rig):
    rig.state.set(snooze_until=(T0 + timedelta(hours=1)).timestamp())
    rig.see(0, answer())
    assert rig.see(2, answer(events=1)) == []
    rig.see(10, answer(events=1, online=False))
    assert "offline" in rig.see(45, answer(events=1, online=False))[0][0]
    after = rig.see(3601, answer(events=1))
    assert len(after) == 1 and "back online" in after[0][0]


def test_outage_is_reported_once_even_across_a_restart(rig):
    down = answer(online=False)
    rig.see(0, answer())
    rig.see(60, down)
    assert rig.see(80, down) == []
    assert rig.see(90, down) == [
        ("🔴 Front door: camera is offline\nSince 11:01 AM", None)
    ]
    rig.restart()
    assert rig.see(200, down) == []
    assert rig.see(300, down) == []
    assert rig.see(360, answer()) == [
        ("✅ Front door: camera is back online (after 5 min)", None)
    ]


def test_eyez_down_then_recording_off_then_failing(rig):
    rig.see(0, answer())
    rig.see(10, None)
    assert rig.see(60, None) == []
    assert "not responding" in rig.see(100, None)[0][0]
    assert "running again" in rig.see(110, answer(**OFF))[0][0]
    assert "switched off" in rig.see(131, answer(**OFF))[0][0]
    assert "on again" in rig.see(140, answer(standby=False))[0][0]
    assert "failing" in rig.see(201, answer(standby=False))[0][0]


def test_disabled_camera_is_silent(rig):
    rig.see(0, answer(online=False))
    rig.see(40, answer(online=False))
    assert rig.see(50, answer(online=False, enabled=False)) == []
    assert rig.state.get("problems") == {}


def test_restart_and_low_power(rig):
    def check(boot, flags, at=0):
        n = len(rig.sent)
        rig.w.machine(boot, flags, T0 + timedelta(seconds=at))
        return [t[:1] for t, _ in rig.sent[n:]]

    assert check("a", 0) == []  # the first run ever is not a restart
    assert check("a", 0x1, 30) == ["⚡"]
    assert check("a", 0x50005, 60) == []  # still low
    assert check("b", 0x10000, 90) == ["🔄"]  # low power was already sent today
    assert check("b", 0x10000, 90000) == []  # an old dip is not news
    assert check("b", 0x10001, 90000) == ["⚡"]
    assert check("b", None, 200000) == []


def report(when, **values):
    return {"received_at": when, "copied": 0, "failed": 0, "error": "", **values}


def test_backup_reports_are_passed_on_once(rig):
    def check(rep, day, hour, minute=0):
        n = len(rig.sent)
        rig.w.backup(rep, datetime(2026, 12, day, hour, minute))
        return [t for t, _ in rig.sent[n:]]

    assert check(None, 13, 13) == []  # switched on in the afternoon: last night is not judged
    good = report("2026-12-14T01:02:00", copied=12)
    assert check(good, 14, 1, 3) == ["✅ Backup done: 12 clips copied"]
    assert rig.silent[-1] is True
    rig.restart()
    assert check(good, 14, 1, 4) == []
    assert check(good, 14, 4, 30) == []  # on time
    assert check(good, 15, 4, 29) == []
    assert "didn't report" in check(good, 15, 4, 30)[0]
    assert rig.silent[-1] is False
    assert check(good, 15, 9) == []  # said once
    late = report("2026-12-15T09:30:00")
    assert check(late, 15, 9, 31) == ["✅ Backup done: no new clips"]
    bad = report("2026-12-16T01:05:00", copied=10, failed=2)
    assert check(bad, 16, 1, 6) == ["🟠 Backup incomplete: 10 copied, 2 failed"]
    assert rig.silent[-1] is False
    assert check(bad, 16, 5) == []  # it did report
    worse = report("2026-12-17T01:05:00", error="less than 20 GB free, not copying")
    assert check(worse, 17, 1, 6) == ["🔴 Backup failed: less than 20 GB free, not copying"]


class FakeEyez:
    def __init__(self):
        self.data = answer()

    def cameras(self):
        return self.data

    def snapshot(self, _cam):
        return b"now"

    def backup(self):
        return True, {"last_success_at": "2026-12-13T01:02:00"}


class Box:
    def __init__(self):
        self.sent = []

    def add(self, text, photo=None):
        self.sent.append((text, photo))


def new_chat(state):
    return notify.Chat(state, Box(), FakeEyez())


def say(chat, text, sender=1, kind="private", age=0):
    chat.outbox.sent.clear()
    message = {
        "chat": {"id": sender, "type": kind},
        "text": text,
        "date": T0.timestamp() - age,
    }
    chat.handle({"message": message}, T0)
    return list(chat.outbox.sent)


def test_pairing_and_only_the_owner_is_heard(rig):
    chat = new_chat(rig.state)
    assert say(chat, "/start") == []
    assert say(chat, notify.PHOTO) == []
    assert say(chat, chat.code, kind="group") == []
    assert say(chat, chat.code)[0][0].startswith("✅ Connected")
    assert say(chat, notify.PHOTO, sender=2) == []
    assert say(chat, chat.code, sender=2) == []
    assert say(chat, notify.PHOTO) == [("Front door at 11:00 AM", b"now")]
    assert say(chat, notify.PHOTO, age=600) == []
    assert new_chat(notify.State(rig.path)).code == ""


def test_pairing_code_cannot_be_guessed_forever(rig):
    chat = new_chat(rig.state)
    for _ in range(notify.PAIR_ATTEMPTS):
        say(chat, "wrong")
    assert say(chat, chat.code) == []


def test_buttons(rig):
    rig.state.set(chat_id=1)
    chat = new_chat(rig.state)
    assert "until 12:00 PM" in say(chat, notify.SNOOZE)[0][0]
    assert rig.w.snoozed(T0 + timedelta(minutes=59))
    assert not rig.w.snoozed(T0 + timedelta(minutes=61))
    assert "until 7:00 AM" in say(chat, "/morning")[0][0]
    assert rig.w.snoozed(datetime(2026, 12, 14, 6, 59))
    assert not rig.w.snoozed(datetime(2026, 12, 14, 7, 0))
    assert "off until 7:00 AM" in say(chat, notify.STATUS)[0][0]
    say(chat, notify.RESUME)
    status = say(chat, "hello?")[0][0]
    assert "Last good backup: Sun 1:02 AM" in status
    assert "watching" in status and "5 of 40 GB" in status and "alerts: on" in status
    chat.eyez.data = None
    assert "not responding" in say(chat, notify.PHOTO)[0][0]


def test_outbox_retries_and_uploads(tmp_path, monkeypatch):
    seen, codes, done = [], [500, 400, 200], threading.Event()

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"]))
            code = codes[len(seen)]
            seen.append((self.path.split("/")[-1], body, code))
            self.send_response(code)
            self.end_headers()
            reply = {"ok": code == 200, "result": {}, "description": "x"}
            self.wfile.write(json.dumps(reply).encode())
            if len(seen) == 3:
                done.set()

        def log_message(self, *_args):
            pass

    srv = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setattr(notify.time, "sleep", lambda _s: None)
    state = notify.State(tmp_path / "s.json")
    state.set(chat_id=1)
    api = notify.Telegram("TOK", f"http://127.0.0.1:{srv.server_port}")
    box = notify.Outbox(api, state, "https://x.example")
    box.add("first")
    box.add("second", b"\xff\xd8jpeg", clip="camera=cam-0&at=x")
    threading.Thread(target=box.run, daemon=True).start()
    assert done.wait(10)
    srv.shutdown()
    # 500 is retried, 400 is dropped, then the photo goes out
    assert [(m, c) for m, _, c in seen] == [
        ("sendMessage", 500),
        ("sendMessage", 400),
        ("sendPhoto", 200),
    ]
    assert b"\xff\xd8jpeg" in seen[2][1] and b"https://x.example/?camera=cam-0&at=x" in seen[2][1]
