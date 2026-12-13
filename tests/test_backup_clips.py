"""Clip backup: copying, retention and distrust of ids, against a local fake EYEz."""

from __future__ import annotations

from datetime import date
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
import sys
import threading
from urllib.parse import parse_qs, unquote, urlparse

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import backup_clips as b

TODAY = date(2026, 12, 13)


@pytest.fixture
def eyez():
    """clips: id -> (content, size EYEz claims)"""

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            u = urlparse(self.path)
            if u.path == "/api/recordings":
                page = int(parse_qs(u.query)["page"][0])
                rows = [
                    {"id": i, "size_bytes": n, "started_at": i, "ended_at": "2026-12-13T11:00:00"}
                    for i, (_, n) in srv.clips.items()
                ][(page - 1) * 100 : page * 100]
                body = json.dumps({"recordings": rows}).encode()
            else:
                cid = unquote(u.path.removeprefix("/api/recordings/media/"))
                srv.downloads.append(cid)
                body = srv.clips[cid][0]
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args):
            pass

    srv = HTTPServer(("127.0.0.1", 0), Handler)
    srv.clips, srv.downloads = {}, []
    srv.url = f"http://127.0.0.1:{srv.server_port}"
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv
    srv.shutdown()


def add(srv, cid, body=b"video", size=None):
    srv.clips[cid] = (body, len(body) if size is None else size)


def run(srv, dest, days=30, max_gb=100):
    return b.backup(srv.url, dest, days, max_gb, 0, TODAY)["failed"]


def files(dest):
    return sorted(p.relative_to(dest).as_posix() for p in dest.rglob("*") if p.is_file())


def test_copies_every_page_once(eyez, tmp_path):
    for i in range(250):
        add(eyez, f"cam-0/2026-12-13/{i // 60:02d}-{i % 60:02d}-00")
    assert run(eyez, tmp_path) == 0
    assert len(files(tmp_path)) == 250 and len(eyez.downloads) == 250
    assert run(eyez, tmp_path) == 0
    assert len(eyez.downloads) == 250


def test_copies_survive_deletion_on_the_camera_machine(eyez, tmp_path):
    add(eyez, "cam-0/2026-12-13/11-23-34")
    run(eyez, tmp_path)
    eyez.clips.clear()
    run(eyez, tmp_path)
    assert files(tmp_path) == ["cam-0/2026-12-13/11-23-34.mp4"]


def test_truncated_download_is_not_kept_and_is_retried(eyez, tmp_path):
    cid = "cam-0/2026-12-13/11-23-34"
    add(eyez, cid, b"vid", size=99)
    add(eyez, "cam-0/2026-12-13/12-00-00")
    assert run(eyez, tmp_path) == 1
    assert files(tmp_path) == ["cam-0/2026-12-13/12-00-00.mp4"]
    add(eyez, cid, b"video")
    assert run(eyez, tmp_path) == 0
    assert (tmp_path / f"{cid}.mp4").read_bytes() == b"video"


@pytest.mark.parametrize(
    "cid", ["../../evil", "cam-0/../../x", "C:/Windows/x", "cam-0/2026-12-13/..", "cam-0/2026-12-13/a b", "/etc/x/y"]
)
def test_unexpected_ids_never_become_paths(eyez, tmp_path, cid):
    add(eyez, cid)
    dest = tmp_path / "dest"
    dest.mkdir()
    assert run(eyez, dest) == 1
    assert eyez.downloads == [] and files(tmp_path) == []


def test_old_copies_go_and_other_files_stay(eyez, tmp_path):
    for name in ("cam-0/2026-11-12/10-00-00.mp4", "cam-0/2026-11-13/10-00-00.mp4", "cam-0/2026-11-01/mine.mp4", "notes.txt"):
        p = tmp_path / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"x")
    add(eyez, "cam-0/2026-11-10/10-00-00")  # too old to fetch
    run(eyez, tmp_path)
    assert files(tmp_path) == ["cam-0/2026-11-01/mine.mp4", "cam-0/2026-11-13/10-00-00.mp4", "notes.txt"]
    assert not (tmp_path / "cam-0/2026-11-12").exists()


def test_size_cap_removes_the_oldest_first(eyez, tmp_path):
    for day in (10, 11, 12):
        add(eyez, f"cam-0/2026-12-{day}/10-00-00", b"x" * 1024)
    run(eyez, tmp_path, max_gb=2048 / 1024**3)
    assert files(tmp_path) == ["cam-0/2026-12-11/10-00-00.mp4", "cam-0/2026-12-12/10-00-00.mp4"]


def test_unreachable_is_retried_then_reported(monkeypatch):
    waits = []
    clock = [0.0]
    monkeypatch.setattr(b.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(b.time, "sleep", lambda s: (waits.append(s), clock.__setitem__(0, clock[0] + s)))
    monkeypatch.setattr(b, "list_clips", lambda _base: (_ for _ in ()).throw(OSError("down")))
    with pytest.raises(OSError):
        b.list_clips_patiently("http://x", 30)
    assert waits == [600, 600, 600]


def test_report_reaches_eyez_and_gives_up_quietly(monkeypatch):
    got = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            got.append((self.path, json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
            self.send_response(500 if len(got) == 1 else 200)
            self.end_headers()

        def log_message(self, *_args):
            pass

    monkeypatch.setattr(b.time, "sleep", lambda _s: None)
    srv = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{srv.server_port}"
    assert b.send_report(url, {"copied": 3, "failed": 0})
    assert got == [("/api/backup/report", {"copied": 3, "failed": 0})] * 2
    srv.shutdown()
    srv.server_close()
    assert not b.send_report(url, {"copied": 3, "failed": 0})


def test_eyez_keeps_the_last_report_and_last_success(tmp_path):
    import asyncio

    import httpx

    from app import create_app
    from config import AppSettings

    async def go():
        transport = httpx.ASGITransport(app=create_app(AppSettings(data_dir=tmp_path)))
        async with httpx.AsyncClient(transport=transport, base_url="http://t") as c:
            url = "/api/backup/report"
            assert (await c.get(url)).json() == {"report": None}
            good = (await c.post(url, json={"copied": 2, "failed": 0})).json()["report"]
            assert good["last_success_at"] == good["received_at"]
            await c.post(url, json={"error": "disk full"})
            last = (await c.get(url)).json()["report"]
            assert last["error"] == "disk full"
            assert last["last_success_at"] == good["received_at"]
            assert (await c.post(url, json={"error": "x" * 201})).status_code == 422

    asyncio.run(go())
