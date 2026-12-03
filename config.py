"""Centralized, persistent configuration for the multi-camera home NVR."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import json
import logging
import os
from pathlib import Path
import sys
import threading
from typing import Any

logger = logging.getLogger("surveillance.config")

IS_LINUX = sys.platform.startswith("linux")

# Windows keeps its original C:\SurveillanceData root; Linux (Raspberry Pi) defaults to a
# folder in the service user's home and is normally pointed at a USB drive via the env var.
_PLATFORM_DATA_DIR = (
    Path.home() / "eyez-data" if IS_LINUX else Path(r"C:\SurveillanceData")
)
DEFAULT_DATA_DIR = Path(os.getenv("SURVEILLANCE_DATA_DIR", str(_PLATFORM_DATA_DIR)))

# Capture pipelines:
# - "decode": decode every frame, apply night vision + overlay, re-encode JPEG for live view
#   (original behaviour, used on Windows).
# - "passthrough": serve the camera's own MJPEG bytes for live view with no decode, and only
#   decode the frames that are recorded, inside the recorder thread (Raspberry Pi default).
VALID_PIPELINES = {"decode", "passthrough"}
_DEFAULT_PIPELINE = "passthrough" if IS_LINUX else "decode"
VALID_RECORD_MODES = {"always", "motion", "off"}
VALID_MOTION_SENSITIVITIES = {"low", "medium", "high", "off"}


def _env_int(name: str, default: int) -> int:
    value = os.getenv(name)
    if value is None:
        return default
    try:
        return int(value)
    except ValueError:
        return default


def _env_float(name: str, default: float) -> float:
    value = os.getenv(name)
    if value is None:
        return default
    try:
        return float(value)
    except ValueError:
        return default


def _env_choice(name: str, default: str, choices: set[str]) -> str:
    value = (os.getenv(name) or default).strip().lower()
    return value if value in choices else default


def _env_bool(name: str, default: bool) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


@dataclass
class CameraConfig:
    id: str
    index: int
    name: str
    enabled: bool = True
    recording: bool = True
    record_mode: str = "always"
    motion_sensitivity: str = "medium"
    show_timestamp: bool = True
    night_mode: str = "auto"
    width: int = 1280
    height: int = 720
    fps: int = 30
    # Stable device path (Linux: /dev/v4l/by-id/...-video-index0). Empty = use `index`.
    device: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "CameraConfig":
        raw_nv = str(data.get("night_mode", "auto")).strip().lower()
        if raw_nv not in {"auto", "on", "off"}:
            raw_nv = "auto"

        raw_mode = str(data.get("record_mode", "")).strip().lower()
        if raw_mode in VALID_RECORD_MODES:
            record_mode = raw_mode
            recording = record_mode != "off"
        else:
            recording = bool(data.get("recording", True))
            record_mode = "always" if recording else "off"

        raw_motion = str(data.get("motion_sensitivity", "medium")).strip().lower()
        if raw_motion not in VALID_MOTION_SENSITIVITIES:
            raw_motion = "medium"

        return cls(
            id=str(data["id"]),
            index=int(data["index"]),
            name=str(data.get("name") or f"Camera {data['index']}"),
            enabled=bool(data.get("enabled", True)),
            recording=recording,
            record_mode=record_mode,
            motion_sensitivity=raw_motion,
            show_timestamp=True,
            night_mode=raw_nv,
            width=int(data.get("width", 1280)),
            height=int(data.get("height", 720)),
            fps=int(data.get("fps", 30)),
            device=str(data.get("device") or ""),
        )


@dataclass
class AppSettings:
    data_dir: Path = field(default_factory=lambda: DEFAULT_DATA_DIR)
    host: str = field(default_factory=lambda: os.getenv("SURVEILLANCE_HOST", "127.0.0.1"))
    port: int = field(default_factory=lambda: _env_int("SURVEILLANCE_PORT", 8000))
    segment_duration_seconds: int = field(
        default_factory=lambda: _env_int("SURVEILLANCE_SEGMENT_SECONDS", 300)
    )
    max_storage_gb: float = field(
        default_factory=lambda: _env_float("SURVEILLANCE_MAX_STORAGE_GB", 50.0)
    )
    max_retention_days: int = field(
        default_factory=lambda: _env_int("SURVEILLANCE_MAX_RETENTION_DAYS", 7)
    )
    auto_record_new_cameras: bool = field(
        default_factory=lambda: _env_bool("SURVEILLANCE_AUTO_RECORD", True)
    )
    default_width: int = field(
        default_factory=lambda: _env_int("SURVEILLANCE_WIDTH", 1280)
    )
    default_height: int = field(
        default_factory=lambda: _env_int("SURVEILLANCE_HEIGHT", 720)
    )
    default_fps: int = field(default_factory=lambda: _env_int("SURVEILLANCE_FPS", 30))
    jpeg_quality: int = field(
        default_factory=lambda: _env_int("SURVEILLANCE_JPEG_QUALITY", 80)
    )
    max_probe_cameras: int = field(
        default_factory=lambda: _env_int("SURVEILLANCE_MAX_CAMERAS", 8)
    )
    reconnect_delay: float = field(
        default_factory=lambda: _env_float("SURVEILLANCE_RECONNECT_DELAY", 2.0)
    )
    pipeline: str = field(
        default_factory=lambda: _env_choice(
            "SURVEILLANCE_PIPELINE", _DEFAULT_PIPELINE, VALID_PIPELINES
        )
    )
    # Frames per second written to recordings (0 = every captured frame).
    record_fps: float = field(
        default_factory=lambda: _env_float("SURVEILLANCE_RECORD_FPS", 15.0 if IS_LINUX else 0.0)
    )
    # "auto" = h264_v4l2m2m (Pi hardware encoder) on Linux when available, else libx264.
    video_encoder: str = field(
        default_factory=lambda: os.getenv("SURVEILLANCE_ENCODER", "auto").strip()
    )
    # Target bitrate for the hardware encoder (libx264 keeps CRF 26).
    hw_bitrate_kbps: int = field(
        default_factory=lambda: _env_int("SURVEILLANCE_HW_BITRATE_KBPS", 1200)
    )
    # Max frames buffered per recorder. 60 raw 720p BGR frames is ~166 MB, too much for a Pi.
    recorder_queue_frames: int = field(
        default_factory=lambda: _env_int("SURVEILLANCE_RECORDER_QUEUE", 8 if IS_LINUX else 60)
    )
    # Software night vision: "full" (denoise + gamma + CLAHE) or "lite" (gamma LUT only).
    night_vision_profile: str = field(
        default_factory=lambda: os.getenv(
            "SURVEILLANCE_NIGHT_VISION", "lite" if IS_LINUX else "full"
        ).strip().lower()
    )
    # Max frames per second sent to each live viewer (0 = every frame).
    live_fps: float = field(
        default_factory=lambda: _env_float("SURVEILLANCE_LIVE_FPS", 10.0 if IS_LINUX else 0.0)
    )
    # Motion detection analysis rate (FPS) and default sensitivity preset.
    motion_fps: float = field(
        default_factory=lambda: _env_float("SURVEILLANCE_MOTION_FPS", 5.0)
    )
    default_motion_sensitivity: str = field(
        default_factory=lambda: _env_choice(
            "SURVEILLANCE_MOTION_SENSITIVITY", "medium", VALID_MOTION_SENSITIVITIES
        )
    )
    # Motion-triggered recording pre-roll and post-roll durations (seconds).
    motion_preroll_seconds: float = field(
        default_factory=lambda: _env_float("SURVEILLANCE_MOTION_PREROLL_SECONDS", 4.0)
    )
    motion_postroll_seconds: float = field(
        default_factory=lambda: _env_float("SURVEILLANCE_MOTION_POSTROLL_SECONDS", 10.0)
    )


class ConfigStore:
    """Thread-safe persistent JSON store under `<data_dir>/config.json`."""

    def __init__(
        self,
        settings: AppSettings,
        *,
        cli_overrides: set[str] | None = None,
    ) -> None:
        self.settings = settings
        self._cli_overrides: set[str] = set(cli_overrides or ())
        self._lock = threading.RLock()
        self.config_path = self.settings.data_dir / "config.json"
        self.cameras: dict[str, CameraConfig] = {}

        self.settings.data_dir.mkdir(parents=True, exist_ok=True)
        self._load()

    def _load(self) -> None:
        if not self.config_path.exists():
            self._save_unlocked()
            return
        try:
            raw = json.loads(self.config_path.read_text(encoding="utf-8"))
        except Exception:
            logger.exception("Failed to read %s; using defaults", self.config_path)
            return

        if (
            "segment_duration_seconds" in raw
            and "segment_duration_seconds" not in self._cli_overrides
        ):
            self.settings.segment_duration_seconds = max(
                10, int(raw["segment_duration_seconds"])
            )
        if "max_storage_gb" in raw and "max_storage_gb" not in self._cli_overrides:
            self.settings.max_storage_gb = max(0.0, float(raw["max_storage_gb"]))
        if (
            "max_retention_days" in raw
            and "max_retention_days" not in self._cli_overrides
        ):
            self.settings.max_retention_days = max(0, int(raw["max_retention_days"]))
        if (
            "auto_record_new_cameras" in raw
            and "auto_record_new_cameras" not in self._cli_overrides
        ):
            self.settings.auto_record_new_cameras = bool(raw["auto_record_new_cameras"])

        for cam_id, cam_data in raw.get("cameras", {}).items():
            try:
                cam_data = dict(cam_data)
                cam_data.setdefault("id", cam_id)
                self.cameras[cam_id] = CameraConfig.from_dict(cam_data)
            except Exception:
                logger.warning("Skipping invalid camera config for %s", cam_id)

        if self._cli_overrides:
            self._save_unlocked()

    def _save_unlocked(self) -> None:
        payload = {
            "segment_duration_seconds": self.settings.segment_duration_seconds,
            "max_storage_gb": self.settings.max_storage_gb,
            "max_retention_days": self.settings.max_retention_days,
            "auto_record_new_cameras": self.settings.auto_record_new_cameras,
            "cameras": {
                cam_id: cam.to_dict() for cam_id, cam in sorted(self.cameras.items())
            },
        }
        tmp_path = self.config_path.with_suffix(".tmp")
        tmp_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        tmp_path.replace(self.config_path)

    def save(self) -> None:
        with self._lock:
            self._save_unlocked()

    def ensure_camera(
        self, index: int, default_name: str | None = None
    ) -> CameraConfig:
        cam_id = f"cam-{index}"
        with self._lock:
            existing = self.cameras.get(cam_id)
            if existing is not None:
                return existing
            return self._create_camera_unlocked(cam_id, index, default_name)

    def ensure_camera_device(
        self, device: str, index: int, default_name: str | None = None
    ) -> CameraConfig:
        """Find or create a camera by its stable device path (Linux /dev/v4l/by-id).

        New cameras get the lowest free `cam-N` id so ids stay short and recordings keep a
        stable folder even if the kernel renumbers /dev/videoN after a replug or reboot.
        """
        with self._lock:
            for cam in self.cameras.values():
                if cam.device == device:
                    if cam.index != index:
                        cam.index = index
                        self._save_unlocked()
                    return cam
            n = 0
            while f"cam-{n}" in self.cameras:
                n += 1
            cam = self._create_camera_unlocked(f"cam-{n}", index, default_name)
            cam.device = device
            self._save_unlocked()
            return cam

    def _create_camera_unlocked(
        self, cam_id: str, index: int, default_name: str | None
    ) -> CameraConfig:
        auto_rec = self.settings.auto_record_new_cameras
        cam = CameraConfig(
            id=cam_id,
            index=index,
            name=default_name or f"Camera {index + 1}",
            enabled=True,
            recording=auto_rec,
            record_mode="always" if auto_rec else "off",
            motion_sensitivity=self.settings.default_motion_sensitivity,
            show_timestamp=True,
            width=self.settings.default_width,
            height=self.settings.default_height,
            fps=self.settings.default_fps,
        )
        self.cameras[cam_id] = cam
        self._save_unlocked()
        return cam

    def get_camera(self, cam_id: str) -> CameraConfig | None:
        with self._lock:
            return self.cameras.get(cam_id)

    def list_cameras(self) -> list[CameraConfig]:
        with self._lock:
            return sorted(self.cameras.values(), key=lambda c: c.index)

    def update_camera(
        self,
        cam_id: str,
        *,
        name: str | None = None,
        recording: bool | None = None,
        record_mode: str | None = None,
        motion_sensitivity: str | None = None,
        show_timestamp: bool | None = None,
        night_mode: str | None = None,
        enabled: bool | None = None,
    ) -> CameraConfig | None:
        with self._lock:
            cam = self.cameras.get(cam_id)
            if cam is None:
                return None
            if name is not None:
                cleaned = name.strip()
                if cleaned:
                    cam.name = cleaned[:60]
            if record_mode is not None:
                cleaned_mode = record_mode.strip().lower()
                if cleaned_mode in VALID_RECORD_MODES:
                    cam.record_mode = cleaned_mode
                    cam.recording = cleaned_mode != "off"
            elif recording is not None:
                cam.recording = bool(recording)
                cam.record_mode = "always" if cam.recording else "off"
            if motion_sensitivity is not None:
                cleaned_ms = motion_sensitivity.strip().lower()
                if cleaned_ms in VALID_MOTION_SENSITIVITIES:
                    cam.motion_sensitivity = cleaned_ms
            if show_timestamp is not None:
                cam.show_timestamp = show_timestamp
            if night_mode is not None:
                cleaned_nv = night_mode.strip().lower()
                if cleaned_nv in {"auto", "on", "off"}:
                    cam.night_mode = cleaned_nv
            if enabled is not None:
                cam.enabled = enabled
            self._save_unlocked()
            return cam

    def update_retention(
        self,
        *,
        max_storage_gb: float | None = None,
        max_retention_days: int | None = None,
        segment_duration_seconds: int | None = None,
        auto_record_new_cameras: bool | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            if max_storage_gb is not None:
                self.settings.max_storage_gb = max(0.0, round(float(max_storage_gb), 2))
            if max_retention_days is not None:
                self.settings.max_retention_days = max(0, int(max_retention_days))
            if segment_duration_seconds is not None:
                self.settings.segment_duration_seconds = max(
                    10, min(3600, int(segment_duration_seconds))
                )
            if auto_record_new_cameras is not None:
                self.settings.auto_record_new_cameras = bool(auto_record_new_cameras)
            self._save_unlocked()
            return self.get_storage_settings()

    def get_storage_settings(self) -> dict[str, Any]:
        with self._lock:
            return {
                "data_dir": str(self.settings.data_dir),
                "max_storage_gb": self.settings.max_storage_gb,
                "max_retention_days": self.settings.max_retention_days,
                "segment_duration_seconds": self.settings.segment_duration_seconds,
                "auto_record_new_cameras": self.settings.auto_record_new_cameras,
            }
