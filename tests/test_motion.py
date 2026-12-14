"""Unit and integration tests for EYEz EMA motion detection & dual recording modes."""

from __future__ import annotations

import asyncio
from datetime import datetime
import json
from pathlib import Path
import time

import cv2
import httpx
import numpy as np
import pytest

from app import create_app
from config import AppSettings, CameraConfig, ConfigStore
from motion import MotionDetector
from recorder import LoopRecorder
from storage import StorageManager


def _make_frame(
    width: int = 320,
    height: int = 180,
    base: int = 90,
    noise_seed: int | None = None,
    rect: tuple[int, int, int, int, int] | None = None,
) -> np.ndarray:
    frame = np.full((height, width, 3), base, dtype=np.uint8)
    if noise_seed is not None:
        rng = np.random.default_rng(noise_seed)
        noise = rng.integers(-4, 5, size=(height, width, 3), dtype=np.int16)
        frame = np.clip(frame.astype(np.int16) + noise, 0, 255).astype(np.uint8)
    if rect is not None:
        x1, y1, x2, y2, color = rect
        cv2.rectangle(frame, (x1, y1), (x2, y2), (color, color, color), -1)
    return frame


def _encode_jpeg(frame: np.ndarray, quality: int = 85) -> bytes:
    ok, buf = cv2.imencode(".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), quality])
    assert ok
    return buf.tobytes()


# ------------------------------------------------------------------
# MotionDetector unit tests
# ------------------------------------------------------------------
def test_motion_detector_static_noisy_scene_no_false_positives() -> None:
    det = MotionDetector(sensitivity="medium", sample_fps=5.0, warmup_seconds=0.4)
    for i in range(40):
        ts = i * 0.2
        res = det.process_bgr(_make_frame(base=60, noise_seed=i), now=ts)
        assert not res.active, f"False positive on static noisy frame {i}: {res}"
    assert det.get_status()["events_detected"] == 0


def test_motion_detector_uniform_lighting_jump_rejected() -> None:
    det = MotionDetector(sensitivity="medium", sample_fps=5.0, warmup_seconds=0.4)
    # Warm up on dark room
    for i in range(10):
        det.process_bgr(_make_frame(base=40, noise_seed=i), now=i * 0.2)

    # Sudden uniform room light turn-on (+90 across entire frame)
    for j in range(10, 20):
        res = det.process_bgr(_make_frame(base=130, noise_seed=j), now=j * 0.2)
        assert not res.active, f"Uniform light jump caused false motion at step {j}: {res}"
    assert det.get_status()["events_detected"] == 0


def test_motion_detector_detects_moving_object_and_expires_after_hold() -> None:
    det = MotionDetector(
        sensitivity="medium",
        sample_fps=5.0,
        min_persistence_frames=2,
        hold_seconds=1.0,
        warmup_seconds=0.4,
    )
    # Warmup & static baseline
    for i in range(6):
        res = det.process_bgr(_make_frame(base=80), now=i * 0.2)
        assert not res.active

    # Single glitch frame must NOT trigger (persistence=2)
    glitch = det.process_bgr(
        _make_frame(base=80, rect=(60, 40, 140, 140, 230)), now=1.2
    )
    assert not glitch.active

    # Static frame resets streak
    det.process_bgr(_make_frame(base=80), now=1.4)

    # Moving object across 4 consecutive frames triggers on 2nd frame
    triggered = False
    for k in range(4):
        x = 50 + k * 25
        res = det.process_bgr(
            _make_frame(base=80, rect=(x, 30, x + 70, 150, 235)),
            now=1.6 + k * 0.2,
        )
        if res.triggered:
            triggered = True
    assert triggered
    assert det.active
    assert det.get_status()["events_detected"] == 1

    # Hold expires after >1.0s of stillness
    res_still = det.process_bgr(_make_frame(base=80), now=2.6)
    assert res_still.active  # still within 1.0s hold
    res_after = det.process_bgr(_make_frame(base=80), now=4.0)
    assert not res_after.active


def test_motion_detector_jpeg_reduced_grayscale_path() -> None:
    det = MotionDetector(
        sensitivity="medium",
        sample_fps=5.0,
        min_persistence_frames=2,
        hold_seconds=1.0,
        warmup_seconds=0.4,
    )
    bg_jpeg = _encode_jpeg(_make_frame(width=1280, height=720, base=85))
    for i in range(6):
        assert not det.process_jpeg(bg_jpeg, now=i * 0.2).active

    # Move a bright subject across 720p MJPEG frames
    saw_active = False
    for k in range(4):
        x = 200 + k * 90
        mov_jpeg = _encode_jpeg(
            _make_frame(
                width=1280, height=720, base=85, rect=(x, 120, x + 220, 560, 235)
            )
        )
        res = det.process_jpeg(mov_jpeg, now=1.2 + k * 0.2)
        if res.active:
            saw_active = True
    assert saw_active


def test_motion_detector_off_sensitivity() -> None:
    det = MotionDetector(sensitivity="off", sample_fps=5.0)
    assert not det.enabled
    assert not det.wants_sample(1.0)
    res = det.process_bgr(_make_frame(base=10, rect=(0, 0, 200, 150, 250)), now=1.0)
    assert not res.active


# ------------------------------------------------------------------
# LoopRecorder tests (always + motion modes, pre-roll & metadata)
# ------------------------------------------------------------------
def test_recorder_always_mode_tags_motion_and_upgrades_thumbnail(tmp_path: Path) -> None:
    storage = StorageManager(tmp_path)
    recorder = LoopRecorder(
        camera_id="cam-0",
        get_camera_name=lambda: "Test Cam",
        get_segment_duration=lambda: 60,
        storage=storage,
        encoder="libx264",
    )
    recorder.start(mode="always")
    try:
        base_t = time.monotonic()
        # 5 still frames
        for i in range(5):
            recorder.notify_motion(False, 0.0, base_t + i * 0.1)
            recorder.submit_frame(_make_frame(base=40), base_t + i * 0.1)
            time.sleep(0.02)

        # 8 motion frames (bright white block)
        for i in range(5, 13):
            ts = base_t + 1.2 + (i - 5) * 0.1
            recorder.notify_motion(True, 6.5, ts)
            recorder.submit_frame(
                _make_frame(base=40, rect=(60, 20, 260, 160, 240)), ts
            )
            time.sleep(0.02)

        # Allow queue to drain before stopping
        time.sleep(0.4)
    finally:
        recorder.stop()

    clips = storage.list_recordings(force_refresh=True)
    assert len(clips) == 1
    clip = clips[0]
    assert clip["record_mode"] == "always"
    assert clip["has_motion"] is True
    assert clip["motion_count"] >= 1
    assert clip["peak_motion_pct"] >= 6.0
    assert len(clip["motion_events"]) >= 1
    assert clip["motion_events"][0]["start_sec"] >= 1.0

    # Verify thumbnail was upgraded to the bright motion frame (mean > 70 vs dark 40)
    _, thumb_path, _ = storage.resolve_clip_paths(clip["id"])
    thumb = cv2.imread(str(thumb_path))
    assert thumb is not None
    assert float(np.mean(thumb)) > 70.0


def test_recorder_motion_mode_idle_then_preroll_trigger_and_postroll_close(
    tmp_path: Path,
) -> None:
    storage = StorageManager(tmp_path)
    recorder = LoopRecorder(
        camera_id="cam-0",
        get_camera_name=lambda: "Porch",
        get_segment_duration=lambda: 60,
        storage=storage,
        encoder="libx264",
        preroll_seconds=2.0,
        postroll_seconds=1.0,
    )
    recorder.start(mode="motion")
    try:
        t0 = time.monotonic()
        # Standby phase: buffer compressed pre-roll frames, NO motion
        for i in range(6):
            ts = t0 + i * 0.15
            recorder.notify_motion(False, 0.0, ts)
            if recorder.wants_preroll(ts):
                recorder.buffer_preroll_jpeg(
                    _encode_jpeg(_make_frame(base=50)), ts, prepared=True
                )
        time.sleep(0.15)
        assert recorder.get_status()["standby"] is True
        assert recorder.get_status()["active"] is False
        assert storage.list_recordings(force_refresh=True) == []

        # Motion trigger: flushes pre-roll + writes motion frames
        trig_t = t0 + 1.0
        recorder.notify_motion(True, 4.2, trig_t)
        for i in range(6):
            ts = trig_t + i * 0.1
            recorder.notify_motion(True, 4.2 + i * 0.2, ts)
            recorder.submit_frame(
                _make_frame(base=50, rect=(80, 30, 220, 150, 230)), ts
            )
            time.sleep(0.02)

        # Post-roll expires (>1.0s after last motion)
        end_t = trig_t + 1.8
        recorder.notify_motion(False, 0.0, end_t)
        time.sleep(0.6)

        assert recorder.get_status()["standby"] is True
        assert recorder.get_status()["active"] is False
    finally:
        recorder.stop()

    clips = storage.list_recordings(force_refresh=True)
    assert len(clips) == 1
    clip = clips[0]
    assert clip["record_mode"] == "motion"
    assert clip["has_motion"] is True
    assert clip["peak_motion_pct"] >= 4.2
    # Pre-roll frames came before trigger, so motion event starts > 0.3s into clip
    assert clip["motion_events"][0]["start_sec"] > 0.3


def test_backlog_stays_in_its_own_clip(tmp_path: Path, monkeypatch) -> None:
    """An encoder slower than the camera must not leave frames behind for the next clip."""
    storage = StorageManager(tmp_path)
    recorder = LoopRecorder(
        camera_id="cam-0",
        get_camera_name=lambda: "Porch",
        get_segment_duration=lambda: 60,
        storage=storage,
        encoder="libx264",
        queue_frames=2,
        preroll_seconds=1.0,
        postroll_seconds=1.0,
    )
    encode = recorder._encode_frame

    def slow_encode(*args, **kwargs) -> None:
        time.sleep(0.03)
        encode(*args, **kwargs)

    monkeypatch.setattr(recorder, "_encode_frame", slow_encode)
    jpeg = _encode_jpeg(_make_frame())

    def event(t0: float) -> None:
        """1 s of pre-roll, 0.3 s of motion, 1 s of post-roll, all faster than real time."""
        for i in range(33):
            ts = t0 + i * 0.1
            moving = 10 <= i < 14
            recorder.notify_motion(moving, 5.0 if moving else 0.0, ts)
            if recorder.wants_frame(ts):
                recorder.submit_jpeg(jpeg, ts, prepared=True)
            elif recorder.wants_preroll(ts):
                recorder.buffer_preroll_jpeg(jpeg, ts, prepared=True)
            if i == 10:
                wait_for(lambda: recorder.get_status()["active"])

    def wait_for(done) -> None:
        deadline = time.monotonic() + 10
        while not done():
            assert time.monotonic() < deadline
            time.sleep(0.01)

    recorder.start(mode="motion")
    try:
        t0 = time.monotonic()
        for n in range(2):
            event(t0 + n * 40)
            wait_for(lambda: recorder.get_status()["segments_completed"] > n)
            time.sleep(1.1)  # clip ids have one-second resolution
    finally:
        recorder.stop()

    clips = storage.list_recordings(force_refresh=True)
    assert len(clips) == 2
    for clip in clips:
        assert 1.8 < clip["duration_seconds"] < 3.0
        # Tagged where it happened, although it was over by the time it was encoded
        assert [ev["start_sec"] for ev in clip["motion_events"]] == [pytest.approx(1.0, abs=0.2)]


def test_find_the_clip_an_alert_is_about(tmp_path: Path) -> None:
    app = create_app(AppSettings(data_dir=tmp_path))
    day_dir = tmp_path / "recordings" / "cam-0" / "2026-12-02"
    day_dir.mkdir(parents=True)
    for start, end in (("10-00-00", "10:00:20"), ("10-00-22", "10:00:40")):
        (day_dir / f"{start}.mp4").write_bytes(b"\x00" * 2048)
        started = f"2026-12-02T{start.replace('-', ':')}"
        (day_dir / f"{start}.meta.json").write_text(
            json.dumps({"started_at": started, "ended_at": f"2026-12-02T{end}"}), "utf-8"
        )

    async def ask(camera_id: str, at: str) -> tuple[str | None, bool]:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
            resp = await client.get(
                "/api/recordings/at", params={"camera_id": camera_id, "at": at}
            )
            body = resp.json()
            return (body["recording"] or {}).get("filename"), body["pending"]

    def find(camera_id: str, at: str) -> tuple[str | None, bool]:
        return asyncio.run(ask(camera_id, at))

    assert find("cam-0", "2026-12-02T10:00:02") == ("10-00-00.mp4", False)
    assert find("cam-0", "2026-12-02T10:00:19") == ("10-00-00.mp4", False)
    # The recorder opens a clip a moment after the motion
    assert find("cam-0", "2026-12-02T10:00:21") == ("10-00-22.mp4", False)
    assert find("cam-0", "2026-12-02T11:00:00") == (None, False)
    assert find("cam-1", "2026-12-02T10:00:02") == (None, False)
    now = datetime.now().isoformat(timespec="seconds")
    assert find("cam-0", now) == (None, True)  # still being recorded


# ------------------------------------------------------------------
# Config, Storage & FastAPI integration tests
# ------------------------------------------------------------------
def test_config_backward_compat_and_record_mode(tmp_path: Path) -> None:
    cfg_path = tmp_path / "config.json"
    cfg_path.write_text(
        json.dumps(
            {
                "cameras": {
                    "cam-0": {"id": "cam-0", "index": 0, "name": "Legacy", "recording": False}
                }
            }
        ),
        encoding="utf-8",
    )
    store = ConfigStore(AppSettings(data_dir=tmp_path))
    cam = store.get_camera("cam-0")
    assert cam is not None
    assert cam.record_mode == "off"
    assert cam.recording is False
    assert cam.motion_sensitivity == "medium"

    updated = store.update_camera("cam-0", record_mode="motion", motion_sensitivity="high")
    assert updated is not None
    assert updated.record_mode == "motion"
    assert updated.recording is True
    assert updated.motion_sensitivity == "high"


def test_api_motion_filter_and_camera_mode_updates(tmp_path: Path) -> None:
    settings = AppSettings(data_dir=tmp_path)
    app = create_app(settings)

    # Seed two synthetic finalized clips: one legacy (no motion fields), one with motion
    day_dir = tmp_path / "recordings" / "cam-0" / "2026-12-02"
    day_dir.mkdir(parents=True, exist_ok=True)
    (day_dir / "10-00-00.mp4").write_bytes(b"\x00" * 2048)
    (day_dir / "10-00-00.meta.json").write_text(
        json.dumps({"camera_id": "cam-0", "camera_name": "Front", "duration_seconds": 300.0}),
        encoding="utf-8",
    )
    (day_dir / "10-05-00.mp4").write_bytes(b"\x00" * 2048)
    (day_dir / "10-05-00.meta.json").write_text(
        json.dumps(
            {
                "camera_id": "cam-0",
                "camera_name": "Front",
                "duration_seconds": 300.0,
                "record_mode": "always",
                "has_motion": True,
                "motion_count": 1,
                "peak_motion_pct": 2.4,
                "motion_events": [{"start_sec": 12.0, "end_sec": 18.5, "peak_pct": 2.4}],
            }
        ),
        encoding="utf-8",
    )

    # Register a disabled dummy camera so PATCH /api/cameras/cam-0 works without real hardware
    cam_cfg = app.state.config_store.ensure_camera(0, default_name="Front")
    cam_cfg.enabled = False
    app.state.manager._register_stream(cam_cfg)

    async def _run_requests() -> None:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://testserver"
        ) as client:
            resp_all = await client.get("/api/recordings")
            assert resp_all.status_code == 200
            assert resp_all.json()["pagination"]["total_count"] == 2
            assert resp_all.json()["storage"]["motion_clips_count"] == 1

            resp_mot = await client.get("/api/recordings?motion_only=true")
            assert resp_mot.status_code == 200
            body = resp_mot.json()
            assert body["pagination"]["total_count"] == 1
            assert body["recordings"][0]["filename"] == "10-05-00.mp4"
            assert body["recordings"][0]["has_motion"] is True

            patch_mode = await client.patch(
                "/api/cameras/cam-0",
                json={"record_mode": "motion", "motion_sensitivity": "high"},
            )
            assert patch_mode.status_code == 200
            cam_out = patch_mode.json()["camera"]
            assert cam_out["record_mode"] == "motion"
            assert cam_out["motion"]["sensitivity"] == "high"

            # Legacy boolean recording=false still maps to record_mode="off"
            patch_legacy = await client.patch(
                "/api/cameras/cam-0", json={"recording": False}
            )
            assert patch_legacy.status_code == 200
            assert patch_legacy.json()["camera"]["record_mode"] == "off"

    asyncio.run(_run_requests())
