"""Copy finished EYEz clips to another computer. Run it there, on a schedule.

The other computer pulls clips over EYEz's HTTP API (for example its Tailscale address), so the camera
machine holds no password for it: whoever steals the camera machine cannot reach or delete the copies.
Standard library only, so any Python 3.11+ will do.

    python backup_clips.py --url https://<pi>.<tailnet>.ts.net:8443 --dest X:\\EYEz

Clips land in DEST/<camera id>/<date>/<time>.mp4. Copies older than --days, then the oldest beyond
--max-gb, are deleted. Only files with that exact layout are ever touched. Log: DEST/backup.log.

With --report it tells EYEz how it went, which EYEz's Telegram alerts pass on.
"""

from __future__ import annotations

import argparse
from datetime import date, datetime, timedelta
import json
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import re
import shutil
import sys
import time
import urllib.parse
import urllib.request

log = logging.getLogger("backup")

# Ids come from another machine and become paths here, so accept nothing but the expected shape.
CLIP_ID = re.compile(r"([A-Za-z0-9_-]{1,64})/(\d{4}-\d{2}-\d{2})/(\d{2}-\d{2}-\d{2}(?:[-_]\d{1,3})?)")
MIN_FREE_BYTES = 20 * 1024**3


def clip_path(dest: Path, clip_id: str) -> Path | None:
    m = CLIP_ID.fullmatch(clip_id)
    return dest / m[1] / m[2] / f"{m[3]}.mp4" if m else None


def fetch(url: str, timeout: float = 60):
    return urllib.request.urlopen(url, timeout=timeout)


def list_clips(base: str) -> list[dict]:
    clips: dict[str, dict] = {}
    page = 1
    while True:
        with fetch(f"{base}/api/recordings?page_size=100&page={page}") as r:
            batch = json.load(r)["recordings"]
        clips.update((c["id"], c) for c in batch)
        if len(batch) < 100:
            return list(clips.values())
        page += 1


def list_clips_patiently(base: str, retry_minutes: float, every: float = 600) -> list[dict]:
    """The camera machine may be restarting or off the network: keep trying for a while."""
    deadline = time.monotonic() + retry_minutes * 60
    while True:
        try:
            return list_clips(base)
        except OSError as e:
            if time.monotonic() + every > deadline:
                raise
            log.warning("EYEz not reachable (%s), trying again in %d min", e, every // 60)
            time.sleep(every)


def download(base: str, clip: dict, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    part = target.with_suffix(".part")
    try:
        url = f"{base}/api/recordings/media/{urllib.parse.quote(clip['id'])}"
        with fetch(url) as r, part.open("wb") as f:
            shutil.copyfileobj(r, f, 1024 * 1024)
        size = part.stat().st_size
        if size != clip["size_bytes"]:
            raise OSError(f"got {size} of {clip['size_bytes']} bytes")
        os.replace(part, target)
    finally:
        part.unlink(missing_ok=True)
    ended = datetime.fromisoformat(clip["ended_at"]).timestamp()
    os.utime(target, (ended, ended))


def copies(dest: Path) -> list[Path]:
    """Every file this script made, oldest first."""
    found = [
        p
        for p in dest.glob("*/*/*.mp4")
        if clip_path(dest, p.relative_to(dest).with_suffix("").as_posix()) == p
    ]
    return sorted(found, key=lambda p: (p.parent.name, p.name))


def clean(dest: Path, days: int, max_gb: float, today: date) -> int:
    cutoff = (today - timedelta(days=days)).isoformat()
    files = [(p, p.stat().st_size) for p in copies(dest)]
    total = sum(size for _, size in files)
    removed = 0
    for p, size in files:
        if p.parent.name >= cutoff and total <= max_gb * 1024**3:
            break  # oldest first, so the rest is newer still
        p.unlink()
        total -= size
        removed += 1
        for folder in (p.parent, p.parent.parent):
            if not any(folder.iterdir()):
                folder.rmdir()
    return removed


def backup(
    base: str, dest: Path, days: int, max_gb: float, retry_minutes: float, today: date
) -> dict[str, int]:
    """Returns how many clips were copied and how many could not be."""
    clips = list_clips_patiently(base, retry_minutes)
    cutoff = (today - timedelta(days=days)).isoformat()
    copied = failed = have = 0
    for c in sorted(clips, key=lambda c: c["started_at"]):
        target = clip_path(dest, c["id"])
        if target is None:
            log.error("skipped a clip with an unexpected id: %r", c["id"][:100])
            failed += 1
            continue
        if target.parent.name < cutoff:
            continue  # it would be cleaned up straight away
        if target.exists() and target.stat().st_size == c["size_bytes"]:
            have += 1
            continue
        if shutil.disk_usage(dest).free < MIN_FREE_BYTES + c["size_bytes"]:
            raise OSError("less than 20 GB free, not copying")
        try:
            download(base, c, target)
            copied += 1
        except OSError as e:
            log.error("%s: %s", c["id"], e)
            failed += 1
    removed = clean(dest, days, max_gb, today)
    log.info(
        "copied %d, already had %d, failed %d, removed %d old", copied, have, failed, removed
    )
    return {"copied": copied, "failed": failed}


def send_report(base: str, result: dict, tries: int = 3, wait: float = 60) -> bool:
    body = json.dumps(result).encode()
    for left in reversed(range(tries)):
        req = urllib.request.Request(
            f"{base}/api/backup/report", data=body, headers={"Content-Type": "application/json"}
        )
        try:
            with urllib.request.urlopen(req, timeout=30):
                return True
        except OSError as e:
            log.warning("could not report to EYEz: %s", e)
            if left:
                time.sleep(wait)
    return False


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--url", required=True, help="address of EYEz")
    p.add_argument("--dest", required=True, type=Path, help="folder for the copies")
    p.add_argument("--days", type=int, default=30, help="keep copies this long (default 30)")
    p.add_argument("--max-gb", type=float, default=100, help="most space to use (default 100)")
    p.add_argument("--retry-minutes", type=float, default=180, help="keep trying an unreachable EYEz this long (default 180)")
    p.add_argument("--report", action="store_true", help="tell EYEz how the backup went")
    a = p.parse_args()
    if a.days < 1 or a.max_gb <= 0:
        p.error("--days and --max-gb must be positive")
    a.dest.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        handlers=[
            logging.StreamHandler(),
            RotatingFileHandler(a.dest / "backup.log", maxBytes=500_000, backupCount=1, encoding="utf-8"),
        ],
    )
    base = a.url.rstrip("/")
    try:
        result = backup(base, a.dest, a.days, a.max_gb, a.retry_minutes, date.today())
    except Exception as e:
        log.error("backup failed: %s: %s", type(e).__name__, e)
        result = {"error": (str(e) or type(e).__name__)[:200]}
    if a.report:
        send_report(base, result)
    return 1 if result.get("failed") or result.get("error") else 0


if __name__ == "__main__":
    sys.exit(main())
