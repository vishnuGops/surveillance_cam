"""Structured disk storage, metadata indexing, and rolling retention for recordings."""

from __future__ import annotations

from datetime import datetime, timedelta
import json
import logging
import math
from pathlib import Path
import re
import shutil
import threading
import time
from typing import Any
from urllib.parse import quote

logger = logging.getLogger("surveillance.storage")

_SAFE_SEGMENT_RE = re.compile(r"^[A-Za-z0-9._-]+$")
_CACHE_TTL_SECONDS = 15.0


class StorageManager:
    """Manages structured recordings and snapshots under `C:\\SurveillanceData`."""

    def __init__(self, data_dir: Path) -> None:
        self.data_dir = data_dir.resolve()
        self.recordings_dir = self.data_dir / "recordings"
        self.snapshots_dir = self.data_dir / "snapshots"
        self._lock = threading.RLock()
        self._records_cache: list[dict[str, Any]] | None = None
        self._cache_built_at: float = 0.0

        self.recordings_dir.mkdir(parents=True, exist_ok=True)
        self.snapshots_dir.mkdir(parents=True, exist_ok=True)

    def invalidate_cache(self) -> None:
        """Mark the in-memory recording index stale so the next read rescans disk."""
        with self._lock:
            self._records_cache = None
            self._cache_built_at = 0.0

    def cleanup_stale_parts(self) -> int:
        """Remove unfinished `.part.mp4` files left behind by an unclean shutdown."""
        removed = 0
        with self._lock:
            for part_file in self.recordings_dir.rglob("*.part.mp4"):
                try:
                    part_file.unlink(missing_ok=True)
                    removed += 1
                except OSError:
                    logger.warning("Could not remove stale partial file %s", part_file)
            self._prune_empty_dirs_unlocked()
            self._records_cache = None
        if removed:
            logger.info("Cleaned up %d stale partial recording file(s)", removed)
        return removed

    def allocate_segment_paths(
        self, camera_id: str, started_at: datetime
    ) -> tuple[Path, Path, Path, Path]:
        """Return `(part_mp4, final_mp4, thumb_jpg, meta_json)` for a new loop."""
        date_str = started_at.strftime("%Y-%m-%d")
        base_stem = started_at.strftime("%H-%M-%S")
        with self._lock:
            day_dir = self.recordings_dir / camera_id / date_str
            day_dir.mkdir(parents=True, exist_ok=True)

            stem = base_stem
            suffix = 1
            while (day_dir / f"{stem}.mp4").exists() or (day_dir / f"{stem}.part.mp4").exists():
                stem = f"{base_stem}-{suffix}"
                suffix += 1

            part_mp4 = day_dir / f"{stem}.part.mp4"
            final_mp4 = day_dir / f"{stem}.mp4"
            thumb_jpg = day_dir / f"{stem}.jpg"
            meta_json = day_dir / f"{stem}.meta.json"
            return part_mp4, final_mp4, thumb_jpg, meta_json

    def save_snapshot(self, camera_id: str, jpeg_bytes: bytes) -> Path:
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        dest = self.snapshots_dir / f"{camera_id}_{stamp}.jpg"
        dest.write_bytes(jpeg_bytes)
        return dest

    def _validate_clip_id(self, clip_id: str) -> tuple[str, str, str]:
        parts = clip_id.strip("/").split("/")
        if len(parts) != 3 or not all(_SAFE_SEGMENT_RE.match(p) for p in parts):
            raise ValueError("Invalid recording clip identifier")
        cam_id, date_str, stem = parts
        if stem.endswith(".mp4"):
            stem = stem[:-4]
        return cam_id, date_str, stem

    def resolve_clip_paths(self, clip_id: str) -> tuple[Path, Path, Path]:
        cam_id, date_str, stem = self._validate_clip_id(clip_id)
        base = (self.recordings_dir / cam_id / date_str).resolve()
        if self.recordings_dir not in base.parents:
            raise ValueError("Invalid recording path")
        return (
            base / f"{stem}.mp4",
            base / f"{stem}.jpg",
            base / f"{stem}.meta.json",
        )

    def _read_clip_record(self, mp4_path: Path) -> dict[str, Any] | None:
        if not mp4_path.exists() or mp4_path.name.endswith(".part.mp4"):
            return None
        try:
            rel = mp4_path.relative_to(self.recordings_dir)
        except ValueError:
            return None
        if len(rel.parts) != 3:
            return None

        cam_id, date_str, filename = rel.parts
        stem = mp4_path.stem
        meta_path = mp4_path.with_suffix(".meta.json")
        thumb_path = mp4_path.with_suffix(".jpg")

        meta: dict[str, Any] = {}
        if meta_path.exists():
            try:
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
            except Exception:
                meta = {}

        stat = mp4_path.stat()
        started_at = meta.get("started_at")
        if not started_at:
            try:
                dt = datetime.strptime(f"{date_str} {stem}", "%Y-%m-%d %H-%M-%S")
                started_at = dt.isoformat(timespec="seconds")
            except ValueError:
                started_at = datetime.fromtimestamp(stat.st_mtime).isoformat(
                    timespec="seconds"
                )

        clip_id = f"{cam_id}/{date_str}/{stem}"
        encoded_id = quote(clip_id, safe="/")
        raw_events = meta.get("motion_events")
        motion_events = raw_events if isinstance(raw_events, list) else []
        has_motion = bool(meta.get("has_motion", bool(motion_events)))
        return {
            "id": clip_id,
            "camera_id": cam_id,
            "camera_name": meta.get("camera_name") or cam_id,
            "date": date_str,
            "filename": filename,
            "started_at": started_at,
            "ended_at": meta.get("ended_at"),
            "duration_seconds": round(float(meta.get("duration_seconds", 0.0)), 1),
            "size_bytes": stat.st_size,
            "width": int(meta.get("width", 0)),
            "height": int(meta.get("height", 0)),
            "locked": bool(meta.get("locked", False)),
            "record_mode": str(meta.get("record_mode") or "always"),
            "has_motion": has_motion,
            "motion_count": int(meta.get("motion_count", len(motion_events))),
            "peak_motion_pct": round(float(meta.get("peak_motion_pct", 0.0)), 2),
            "motion_events": motion_events,
            "has_thumbnail": thumb_path.exists(),
            "video_url": f"/api/recordings/media/{encoded_id}",
            "thumbnail_url": (
                f"/api/recordings/thumb/{encoded_id}" if thumb_path.exists() else None
            ),
            "download_url": f"/api/recordings/media/{encoded_id}?download=1",
        }

    def _get_all_recordings_unlocked(
        self, *, force_refresh: bool = False
    ) -> list[dict[str, Any]]:
        now = time.monotonic()
        if (
            not force_refresh
            and self._records_cache is not None
            and (now - self._cache_built_at) < _CACHE_TTL_SECONDS
        ):
            return self._records_cache

        records: list[dict[str, Any]] = []
        if self.recordings_dir.exists():
            for mp4_path in self.recordings_dir.rglob("*.mp4"):
                if mp4_path.name.endswith(".part.mp4"):
                    continue
                rec = self._read_clip_record(mp4_path)
                if rec is not None:
                    records.append(rec)

        records.sort(key=lambda r: (r["started_at"], r["id"]), reverse=True)
        self._records_cache = records
        self._cache_built_at = now
        return records

    def _compute_stats_unlocked(
        self,
        clips: list[dict[str, Any]],
        *,
        max_storage_gb: float,
        max_retention_days: int,
    ) -> dict[str, Any]:
        recordings_bytes = sum(c["size_bytes"] for c in clips)
        locked_count = sum(1 for c in clips if c["locked"])
        motion_clips_count = sum(1 for c in clips if c.get("has_motion"))

        try:
            usage = shutil.disk_usage(self.data_dir)
            disk_total = usage.total
            disk_used = usage.used
            disk_free = usage.free
        except OSError:
            disk_total = disk_used = disk_free = 0

        return {
            "data_dir": str(self.data_dir),
            "recordings_dir": str(self.recordings_dir),
            "snapshots_dir": str(self.snapshots_dir),
            "recordings_bytes": recordings_bytes,
            "recordings_count": len(clips),
            "locked_count": locked_count,
            "motion_clips_count": motion_clips_count,
            "max_storage_gb": max_storage_gb,
            "max_retention_days": max_retention_days,
            "disk_total_bytes": disk_total,
            "disk_used_bytes": disk_used,
            "disk_free_bytes": disk_free,
        }

    def list_recordings(
        self,
        *,
        camera_id: str | None = None,
        date: str | None = None,
        starred_only: bool = False,
        motion_only: bool = False,
        force_refresh: bool = False,
    ) -> list[dict[str, Any]]:
        with self._lock:
            all_clips = self._get_all_recordings_unlocked(force_refresh=force_refresh)
            return [
                dict(rec)
                for rec in all_clips
                if (not camera_id or rec["camera_id"] == camera_id)
                and (not date or rec["date"] == date)
                and (not starred_only or rec["locked"])
                and (not motion_only or rec["has_motion"])
            ]

    def find_clip_at(self, camera_id: str, at: datetime) -> dict[str, Any] | None:
        """The finished clip that covers a moment (Telegram alerts link to one this way)."""
        # A clip opens just after the motion that triggers it.
        latest_start = (at + timedelta(seconds=5)).isoformat(timespec="seconds")
        moment = at.isoformat(timespec="seconds")
        with self._lock:
            hits = [
                rec
                for rec in self._get_all_recordings_unlocked()
                if rec["camera_id"] == camera_id
                and rec["started_at"] <= latest_start
                and (rec["ended_at"] or "") >= moment
            ]
            return dict(min(hits, key=lambda r: r["started_at"])) if hits else None

    def get_recordings_bundle(
        self,
        *,
        camera_id: str | None = None,
        date: str | None = None,
        starred_only: bool = False,
        motion_only: bool = False,
        page: int = 1,
        page_size: int = 25,
        selected_id: str | None = None,
        max_storage_gb: float,
        max_retention_days: int,
        force_refresh: bool = False,
    ) -> dict[str, Any]:
        """Return paginated filtered recordings, available dates, and storage stats in one pass."""
        with self._lock:
            all_clips = self._get_all_recordings_unlocked(force_refresh=force_refresh)
            cam_names: dict[str, str] = {}
            selected_clip: dict[str, Any] | None = None
            for rec in all_clips:
                cid = rec["camera_id"]
                if cid not in cam_names:
                    cam_names[cid] = rec["camera_name"] or cid
                if selected_id and selected_clip is None and rec["id"] == selected_id:
                    selected_clip = dict(rec)
            recording_cameras = [
                {"id": cid, "name": cam_names[cid]} for cid in sorted(cam_names)
            ]
            dates = sorted(
                {
                    rec["date"]
                    for rec in all_clips
                    if not camera_id or rec["camera_id"] == camera_id
                },
                reverse=True,
            )
            filtered = [
                rec
                for rec in all_clips
                if (not camera_id or rec["camera_id"] == camera_id)
                and (not date or rec["date"] == date)
                and (not starred_only or rec["locked"])
                and (not motion_only or rec["has_motion"])
            ]
            safe_page_size = max(1, int(page_size))
            total_count = len(filtered)
            total_bytes = sum(rec["size_bytes"] for rec in filtered)
            total_pages = (
                max(1, math.ceil(total_count / safe_page_size))
                if total_count > 0
                else 1
            )
            safe_page = min(max(1, int(page)), total_pages)
            offset = (safe_page - 1) * safe_page_size
            page_items = [
                dict(rec) for rec in filtered[offset : offset + safe_page_size]
            ]
            stats = self._compute_stats_unlocked(
                all_clips,
                max_storage_gb=max_storage_gb,
                max_retention_days=max_retention_days,
            )
            return {
                "recordings": page_items,
                "dates": dates,
                "recording_cameras": recording_cameras,
                "selected_clip": selected_clip,
                "pagination": {
                    "page": safe_page,
                    "page_size": safe_page_size,
                    "total_count": total_count,
                    "total_pages": total_pages,
                    "total_bytes": total_bytes,
                    "has_prev": safe_page > 1,
                    "has_next": safe_page < total_pages,
                },
                "storage": stats,
            }

    def list_available_dates(self, camera_id: str | None = None) -> list[str]:
        with self._lock:
            all_clips = self._get_all_recordings_unlocked()
            dates = {
                rec["date"]
                for rec in all_clips
                if not camera_id or rec["camera_id"] == camera_id
            }
            return sorted(dates, reverse=True)

    def set_clip_lock(self, clip_id: str, locked: bool) -> dict[str, Any]:
        with self._lock:
            mp4_path, _thumb_path, meta_path = self.resolve_clip_paths(clip_id)
            if not mp4_path.exists():
                raise FileNotFoundError(clip_id)

            meta: dict[str, Any] = {}
            if meta_path.exists():
                try:
                    meta = json.loads(meta_path.read_text(encoding="utf-8"))
                except Exception:
                    meta = {}

            meta["locked"] = bool(locked)
            tmp = meta_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(meta, indent=2), encoding="utf-8")
            tmp.replace(meta_path)

            self._records_cache = None
            updated = self._read_clip_record(mp4_path)
            if updated is None:
                raise FileNotFoundError(clip_id)
            return updated

    def delete_clip(
        self, clip_id: str, *, force: bool = False, prune_dirs: bool = True
    ) -> bool:
        with self._lock:
            mp4_path, thumb_path, meta_path = self.resolve_clip_paths(clip_id)
            if not mp4_path.exists():
                return False
            rec = self._read_clip_record(mp4_path)
            if rec and rec["locked"] and not force:
                raise PermissionError(
                    "Clip is starred/locked. Unstar it before deleting."
                )

            for path in (mp4_path, thumb_path, meta_path):
                try:
                    path.unlink(missing_ok=True)
                except OSError:
                    logger.warning("Failed deleting %s", path)

            self._records_cache = None
            if prune_dirs:
                self._prune_empty_dirs_unlocked()
            return True

    def bulk_delete_clips(
        self,
        clip_ids: list[str],
        *,
        max_storage_gb: float,
        max_retention_days: int,
    ) -> dict[str, Any]:
        """Delete multiple unlocked clips and prune empty directories once."""
        with self._lock:
            deleted_ids: list[str] = []
            skipped_locked: list[str] = []
            failed_ids: list[str] = []
            for clip_id in clip_ids:
                try:
                    if self.delete_clip(clip_id, force=False, prune_dirs=False):
                        deleted_ids.append(clip_id)
                    else:
                        failed_ids.append(clip_id)
                except PermissionError:
                    skipped_locked.append(clip_id)
                except ValueError:
                    failed_ids.append(clip_id)

            if deleted_ids:
                self._prune_empty_dirs_unlocked()
                self._records_cache = None

            all_clips = self._get_all_recordings_unlocked(force_refresh=bool(deleted_ids))
            stats = self._compute_stats_unlocked(
                all_clips,
                max_storage_gb=max_storage_gb,
                max_retention_days=max_retention_days,
            )
            return {
                "deleted": deleted_ids,
                "deleted_count": len(deleted_ids),
                "skipped_locked": skipped_locked,
                "failed": failed_ids,
                "storage": stats,
            }

    def _prune_empty_dirs_unlocked(self) -> None:
        if not self.recordings_dir.exists():
            return
        # Walk bottom-up so empty date folders and empty camera folders are cleaned.
        dirs = sorted(
            [p for p in self.recordings_dir.rglob("*") if p.is_dir()],
            key=lambda p: len(p.parts),
            reverse=True,
        )
        for directory in dirs:
            try:
                if not any(directory.iterdir()):
                    directory.rmdir()
            except OSError:
                pass

    def enforce_retention(
        self, *, max_storage_gb: float, max_retention_days: int
    ) -> dict[str, int]:
        """Delete oldest unlocked clips exceeding retention age or storage budget."""
        deleted_count = 0
        reclaimed_bytes = 0

        with self._lock:
            clips = list(self._get_all_recordings_unlocked(force_refresh=True))
            if not clips:
                return {"deleted_count": 0, "reclaimed_bytes": 0}

            # Process oldest first
            clips_oldest = list(reversed(clips))
            total_bytes = sum(c["size_bytes"] for c in clips_oldest)
            remaining: list[dict[str, Any]] = []

            cutoff: datetime | None = None
            if max_retention_days > 0:
                cutoff = datetime.now() - timedelta(days=max_retention_days)

            # Pass 1: age-based cleanup (unlocked clips only)
            for clip in clips_oldest:
                if cutoff is not None and not clip["locked"]:
                    try:
                        clip_dt = datetime.fromisoformat(clip["started_at"])
                    except ValueError:
                        clip_dt = None
                    if clip_dt is not None and clip_dt < cutoff:
                        if self.delete_clip(clip["id"], force=False, prune_dirs=False):
                            deleted_count += 1
                            reclaimed_bytes += clip["size_bytes"]
                            total_bytes -= clip["size_bytes"]
                            continue
                remaining.append(clip)

            # Pass 2: storage-cap cleanup (unlocked clips only)
            max_bytes = int(max_storage_gb * (1024**3)) if max_storage_gb > 0 else 0
            if max_bytes > 0 and total_bytes > max_bytes:
                for clip in remaining:
                    if total_bytes <= max_bytes:
                        break
                    if clip["locked"]:
                        continue
                    if self.delete_clip(clip["id"], force=False, prune_dirs=False):
                        deleted_count += 1
                        reclaimed_bytes += clip["size_bytes"]
                        total_bytes -= clip["size_bytes"]

            if deleted_count:
                self._prune_empty_dirs_unlocked()
                self._records_cache = None

        if deleted_count:
            logger.info(
                "Retention pruned %d clip(s), reclaimed %.1f MB",
                deleted_count,
                reclaimed_bytes / (1024 * 1024),
            )
        return {
            "deleted_count": deleted_count,
            "reclaimed_bytes": reclaimed_bytes,
        }

    def get_storage_stats(
        self,
        *,
        max_storage_gb: float,
        max_retention_days: int,
        force_refresh: bool = False,
    ) -> dict[str, Any]:
        with self._lock:
            clips = self._get_all_recordings_unlocked(force_refresh=force_refresh)
            return self._compute_stats_unlocked(
                clips,
                max_storage_gb=max_storage_gb,
                max_retention_days=max_retention_days,
            )
