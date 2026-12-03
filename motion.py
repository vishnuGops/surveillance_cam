"""Lightweight EMA frame-differencing motion detector for EYEz USB webcams.

Designed to stay ultra-light across both Windows PCs and Raspberry Pi 3B+
(~0.2 ms/check on x86, ~1.5-3 ms/check on Pi 3B+ at 5 FPS):
- Operates on 160x90 single-channel luma (an exact 1/8th scale of 1280x720, so
  `cv2.IMREAD_REDUCED_GRAYSCALE_8` decodes raw MJPEG frames directly in DCT
  space without full 720p IDCT or RGB conversion).
- Maintains a two-speed exponential moving average (EMA) background model:
  static pixels adapt quickly to gradual lighting drift while active foreground
  pixels adapt slowly to avoid absorbing paused subjects and creating ghosts.
- Rejects single-frame uniform illumination / auto-exposure jumps and requires
  consecutive frame persistence before triggering, with short event hold for
  clean event coalescing.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import threading
import time
from typing import Any

import cv2
import numpy as np

ANALYSIS_WIDTH = 160
ANALYSIS_HEIGHT = 90
ANALYSIS_SIZE = (ANALYSIS_WIDTH, ANALYSIS_HEIGHT)
ANALYSIS_PIXELS = float(ANALYSIS_WIDTH * ANALYSIS_HEIGHT)

VALID_MOTION_SENSITIVITIES = {"low", "medium", "high", "off"}


@dataclass(frozen=True)
class MotionPreset:
    pixel_threshold: int
    min_area_pct: float
    min_contour_px: int


SENSITIVITY_PRESETS: dict[str, MotionPreset] = {
    "high": MotionPreset(pixel_threshold=14, min_area_pct=0.25, min_contour_px=18),
    "medium": MotionPreset(pixel_threshold=20, min_area_pct=0.60, min_contour_px=36),
    "low": MotionPreset(pixel_threshold=28, min_area_pct=1.50, min_contour_px=80),
}

_MORPH_KERNEL = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))


@dataclass(frozen=True)
class MotionResult:
    active: bool = False
    triggered: bool = False
    score_pct: float = 0.0
    raw_score_pct: float = 0.0
    contour_count: int = 0
    bbox: tuple[float, float, float, float] | None = None


class MotionDetector:
    """Per-camera thread-safe EMA background-differencing motion detector."""

    def __init__(
        self,
        sensitivity: str = "medium",
        *,
        sample_fps: float = 5.0,
        min_persistence_frames: int = 2,
        hold_seconds: float = 2.0,
        warmup_seconds: float = 1.5,
        alpha_static: float = 0.08,
        alpha_motion: float = 0.01,
    ) -> None:
        self._lock = threading.Lock()
        cleaned = (sensitivity or "medium").strip().lower()
        self._sensitivity = cleaned if cleaned in VALID_MOTION_SENSITIVITIES else "medium"
        self._sample_fps = max(0.0, float(sample_fps))
        self._min_persistence = max(1, int(min_persistence_frames))
        self._hold_seconds = max(0.0, float(hold_seconds))
        self._warmup_seconds = max(0.0, float(warmup_seconds))
        self._alpha_static = float(alpha_static)
        self._alpha_motion = float(alpha_motion)

        self._bg: np.ndarray | None = None
        self._next_sample_at: float = 0.0
        self._warmup_until: float = 0.0
        self._hit_streak: int = 0
        self._active: bool = False
        self._active_until: float = 0.0
        self._score_pct: float = 0.0
        self._last_motion_at: str | None = None
        self._events_detected: int = 0

    @property
    def sensitivity(self) -> str:
        with self._lock:
            return self._sensitivity

    @property
    def enabled(self) -> bool:
        with self._lock:
            return self._sensitivity != "off"

    @property
    def active(self) -> bool:
        with self._lock:
            return self._active

    def reset(self) -> None:
        """Clear background model and state (call on camera open/reconnect)."""
        with self._lock:
            self._bg = None
            self._next_sample_at = 0.0
            self._warmup_until = 0.0
            self._hit_streak = 0
            self._active = False
            self._active_until = 0.0
            self._score_pct = 0.0

    def set_sensitivity(self, sensitivity: str) -> str:
        cleaned = (sensitivity or "").strip().lower()
        if cleaned not in VALID_MOTION_SENSITIVITIES:
            raise ValueError(
                f"Invalid motion_sensitivity '{sensitivity}' "
                "(expected low, medium, high, or off)"
            )
        with self._lock:
            was_off = self._sensitivity == "off"
            self._sensitivity = cleaned
            if cleaned == "off":
                self._bg = None
                self._hit_streak = 0
                self._active = False
                self._active_until = 0.0
                self._score_pct = 0.0
            elif was_off:
                self._bg = None
                self._hit_streak = 0
                self._next_sample_at = 0.0
            return self._sensitivity

    def wants_sample(self, now: float) -> bool:
        """Return True if a frame at `now` is due for motion analysis."""
        with self._lock:
            if self._sensitivity == "off" or self._sample_fps <= 0:
                return False
            interval = 1.0 / self._sample_fps
            if now + 0.002 < self._next_sample_at:
                return False
            self._next_sample_at += interval
            if self._next_sample_at <= now:
                self._next_sample_at = now + interval
            return True

    def current_state(self, now: float | None = None) -> MotionResult:
        """Cheap non-sampling state check that expires `hold_seconds` on time."""
        ts = now if now is not None else time.monotonic()
        with self._lock:
            if self._sensitivity == "off":
                self._active = False
                self._score_pct = 0.0
                return MotionResult()
            if self._active and ts >= self._active_until:
                self._active = False
                self._score_pct = 0.0
            return MotionResult(
                active=self._active,
                triggered=False,
                score_pct=round(self._score_pct, 2),
            )

    def process_bgr(
        self, frame: np.ndarray, now: float | None = None
    ) -> MotionResult:
        """Analyze a decoded BGR (or grayscale) frame for motion."""
        ts = now if now is not None else time.monotonic()
        with self._lock:
            if self._sensitivity == "off":
                self._active = False
                self._score_pct = 0.0
                return MotionResult()

        if frame.ndim == 3:
            # Resizing first to 160x90 (INTER_AREA) averages 8x8 pixel blocks
            # before grayscale conversion, reducing noise and memory traffic.
            small = cv2.resize(frame, ANALYSIS_SIZE, interpolation=cv2.INTER_AREA)
            gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
        else:
            if frame.shape[1] != ANALYSIS_WIDTH or frame.shape[0] != ANALYSIS_HEIGHT:
                gray = cv2.resize(frame, ANALYSIS_SIZE, interpolation=cv2.INTER_AREA)
            else:
                gray = frame
        return self._evaluate_gray(gray, ts)

    def process_jpeg(
        self, jpeg_bytes: bytes, now: float | None = None
    ) -> MotionResult:
        """Analyze raw MJPEG bytes using libjpeg-turbo 1/8th-scale DCT grayscale decode."""
        ts = now if now is not None else time.monotonic()
        with self._lock:
            if self._sensitivity == "off":
                self._active = False
                self._score_pct = 0.0
                return MotionResult()

        gray = cv2.imdecode(
            np.frombuffer(jpeg_bytes, dtype=np.uint8),
            cv2.IMREAD_REDUCED_GRAYSCALE_8,
        )
        if gray is None:
            return self.current_state(ts)
        if gray.shape[1] != ANALYSIS_WIDTH or gray.shape[0] != ANALYSIS_HEIGHT:
            gray = cv2.resize(gray, ANALYSIS_SIZE, interpolation=cv2.INTER_AREA)
        return self._evaluate_gray(gray, ts)

    def _evaluate_gray(self, gray: np.ndarray, ts: float) -> MotionResult:
        blurred = cv2.GaussianBlur(gray, (5, 5), 0)
        blurred_f32 = blurred.astype(np.float32)

        with self._lock:
            if self._sensitivity == "off":
                self._active = False
                self._score_pct = 0.0
                return MotionResult()

            preset = SENSITIVITY_PRESETS[self._sensitivity]

            # Seed background on first frame or resolution change
            if self._bg is None or self._bg.shape != blurred_f32.shape:
                self._bg = blurred_f32
                self._warmup_until = ts + self._warmup_seconds
                self._hit_streak = 0
                self._active = False
                self._score_pct = 0.0
                return MotionResult()

            # Fast background convergence during initial camera auto-exposure settling
            if ts < self._warmup_until:
                cv2.accumulateWeighted(blurred_f32, self._bg, 0.35)
                self._hit_streak = 0
                self._active = False
                self._score_pct = 0.0
                return MotionResult()

            bg_u8 = cv2.convertScaleAbs(self._bg)
            diff = cv2.absdiff(blurred, bg_u8)

            # Slight noise-floor bump in very dim scenes where webcam gain boosts grain
            mean_luma = float(np.mean(blurred))
            eff_thresh = preset.pixel_threshold + (3 if mean_luma < 50.0 else 0)
            _, raw_mask = cv2.threshold(diff, eff_thresh, 255, cv2.THRESH_BINARY)
            raw_pct = (cv2.countNonZero(raw_mask) / ANALYSIS_PIXELS) * 100.0

            # Uniform illumination / auto-exposure step guard:
            # If the whole frame shifted brightness uniformly while previously still,
            # re-seed background instead of firing a false motion event.
            if not self._active and raw_pct > 65.0:
                signed = blurred_f32 - self._bg
                mean_shift = abs(float(np.mean(signed)))
                diff_std = float(np.std(signed))
                if mean_shift > 15.0 and diff_std < mean_shift * 0.85:
                    self._bg = blurred_f32
                    self._hit_streak = 0
                    self._score_pct = 0.0
                    return MotionResult(raw_score_pct=round(raw_pct, 2))

            # Morphological denoise + connect nearby regions
            cleaned_mask = cv2.morphologyEx(raw_mask, cv2.MORPH_OPEN, _MORPH_KERNEL)
            mask = cv2.dilate(cleaned_mask, _MORPH_KERNEL, iterations=2)

            contours, _ = cv2.findContours(
                mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE
            )
            valid_area = 0.0
            valid_count = 0
            min_x, min_y = ANALYSIS_WIDTH, ANALYSIS_HEIGHT
            max_x, max_y = 0, 0
            for c in contours:
                area = cv2.contourArea(c)
                if area < preset.min_contour_px:
                    continue
                valid_area += area
                valid_count += 1
                x, y, w, h = cv2.boundingRect(c)
                if x < min_x:
                    min_x = x
                if y < min_y:
                    min_y = y
                if x + w > max_x:
                    max_x = x + w
                if y + h > max_y:
                    max_y = y + h

            score_pct = (valid_area / ANALYSIS_PIXELS) * 100.0
            bbox: tuple[float, float, float, float] | None = None
            if valid_count > 0:
                bbox = (
                    round(min_x / ANALYSIS_WIDTH, 3),
                    round(min_y / ANALYSIS_HEIGHT, 3),
                    round((max_x - min_x) / ANALYSIS_WIDTH, 3),
                    round((max_y - min_y) / ANALYSIS_HEIGHT, 3),
                )

            # Two-speed EMA background update (fast on static pixels, slow on moving pixels)
            alpha_map = np.where(
                mask > 0, self._alpha_motion, self._alpha_static
            ).astype(np.float32)
            self._bg += alpha_map * (blurred_f32 - self._bg)

            was_active = self._active
            triggered = False

            if score_pct >= preset.min_area_pct:
                self._hit_streak += 1
                if self._hit_streak >= self._min_persistence or self._active:
                    self._active = True
                    self._active_until = ts + self._hold_seconds
                    self._score_pct = score_pct
                    if not was_active:
                        triggered = True
                        self._events_detected += 1
                        self._last_motion_at = datetime.now().isoformat(
                            timespec="seconds"
                        )
            else:
                self._hit_streak = 0
                if self._active:
                    if ts >= self._active_until:
                        self._active = False
                        self._score_pct = 0.0
                    else:
                        self._score_pct = score_pct
                else:
                    self._score_pct = score_pct

            return MotionResult(
                active=self._active,
                triggered=triggered,
                score_pct=round(self._score_pct, 2),
                raw_score_pct=round(raw_pct, 2),
                contour_count=valid_count,
                bbox=bbox,
            )

    def get_status(self) -> dict[str, Any]:
        with self._lock:
            return {
                "sensitivity": self._sensitivity,
                "enabled": self._sensitivity != "off",
                "active": self._active,
                "score_pct": round(self._score_pct, 2),
                "last_motion_at": self._last_motion_at,
                "events_detected": self._events_detected,
            }
