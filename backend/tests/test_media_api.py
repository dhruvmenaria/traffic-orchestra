"""API + media handling tests. Use generated test-pattern clips (no model, no network)."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from media_fixtures import FFMPEG, make_clip, make_rotated, make_vfr, needs_ffmpeg

pytestmark = needs_ffmpeg


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("TO_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("TO_EMBEDDED_WORKER", "0")
    monkeypatch.setenv("TO_MAX_DURATION_S", "10")
    monkeypatch.setenv("TO_FRONTEND_DIR", str(tmp_path / "no-frontend"))
    from fastapi.testclient import TestClient

    from traffic_orchestra.api import create_app
    from traffic_orchestra.config import get_settings

    app = create_app(get_settings())
    with TestClient(app) as c:
        c.data_dir = tmp_path / "data"  # type: ignore[attr-defined]
        yield c


def upload(client, path: Path, name: str | None = None):
    return client.post("/api/uploads", content=path.read_bytes(), headers={"X-Filename": name or path.name})


LINE = {"a": [0.1, 0.5], "b": [0.9, 0.5], "label_a": "Down", "label_b": "Up"}


def test_health_reports_ffmpeg_and_encoder(client):
    h = client.get("/api/health").json()
    assert h["h264_encoder"] in ("libx264", "libopenh264", "h264_mf")


def test_rejects_wrong_extension(client, tmp_path):
    p = make_clip(tmp_path / "clip.mp4")
    r = upload(client, p, name="clip.avi")
    assert r.status_code == 400


def test_rejects_non_video_bytes_with_mp4_extension(client, tmp_path):
    p = tmp_path / "fake.mp4"
    p.write_bytes(os.urandom(200_000))
    r = upload(client, p)
    assert r.status_code == 422
    assert "video" in r.json()["detail"].lower() or "read" in r.json()["detail"].lower()
    assert not list((client.data_dir / "uploads").glob("*.part"))  # partial upload removed


def test_rejects_corrupt_truncated_mp4_without_index(client, tmp_path):
    # Without +faststart the moov index is at the end; cutting the file loses it -> unreadable.
    src = make_clip(tmp_path / "full.mp4", seconds=3)
    data = src.read_bytes()
    bad = tmp_path / "corrupt.mp4"
    bad.write_bytes(data[: len(data) // 2])
    r = upload(client, bad)
    assert r.status_code == 422


def test_rejects_clip_over_duration_limit(client, tmp_path):
    p = make_clip(tmp_path / "long.mp4", seconds=12)
    r = upload(client, p)
    assert r.status_code == 422 and "limit" in r.json()["detail"]


def test_empty_upload(client, tmp_path):
    p = tmp_path / "empty.mp4"
    p.write_bytes(b"")
    assert upload(client, p).status_code == 400


def test_valid_upload_lifecycle_queue_cancel_delete(client, tmp_path):
    p = make_clip(tmp_path / "ok clip ünïcode.mp4", seconds=3, audio=True)
    r = client.post("/api/uploads", content=p.read_bytes(), headers={"X-Filename": "ok%20clip%20%C3%BCn%C3%AFcode.mp4"})
    assert r.status_code == 201, r.text
    job = r.json()
    assert job["display_name"] == "ok clip ünïcode.mp4"
    assert job["status"] == "uploaded"
    assert len(job["previews"]) == 5 and job["source"]["preview_size"] == [640, 360]
    assert job["source"]["has_audio"] is True and job["source"]["variable_frame_rate"] is False
    jd = client.data_dir / "jobs" / job["id"]
    assert (jd / "source.mp4").exists() and not (jd / "ok clip ünïcode.mp4").exists()  # server-generated name
    assert client.get(job["previews"][2]).headers["content-type"] == "image/jpeg"

    # invalid line (too short) is rejected by validation
    bad = {"analysis": {"line": {"a": [0.5, 0.5], "b": [0.505, 0.5]}}}
    assert client.post(f"/api/jobs/{job['id']}/start", json=bad).status_code == 422
    # invalid region (2 points)
    bad = {"analysis": {"line": LINE, "region": [[0.1, 0.1], [0.2, 0.2]]}}
    assert client.post(f"/api/jobs/{job['id']}/start", json=bad).status_code == 422

    r = client.post(f"/api/jobs/{job['id']}/start", json={"analysis": {"line": LINE}})
    assert r.status_code == 200 and r.json()["status"] == "queued"
    # double start refused while queued
    assert client.post(f"/api/jobs/{job['id']}/start", json={"analysis": {"line": LINE}}).status_code == 409
    # cannot delete an active job
    assert client.delete(f"/api/jobs/{job['id']}").status_code == 409
    # queued jobs cancel immediately (no worker running in this test)
    assert client.post(f"/api/jobs/{job['id']}/cancel").json()["status"] == "cancelled"
    # reanalyse needs previous detections
    assert client.post(f"/api/jobs/{job['id']}/reanalyse", json={"analysis": {"line": LINE}}).status_code == 409
    assert client.delete(f"/api/jobs/{job['id']}").status_code == 200
    assert not jd.exists()
    assert client.get(f"/api/jobs/{job['id']}").status_code == 404


def test_path_safety(client, tmp_path):
    p = make_clip(tmp_path / "c.mp4")
    jid = upload(client, p).json()["id"]
    assert client.get("/api/jobs/..%2F..%2Fetc").status_code == 404
    assert client.get("/api/jobs/not-a-job-id").status_code == 404
    assert client.get(f"/api/jobs/{jid}/files/source.mp4").status_code == 404  # not in the allowlist
    assert client.get(f"/api/jobs/{jid}/files/..%2Fsource.mp4").status_code == 404
    assert client.get(f"/api/jobs/{jid}/data/tracks.jsonl").status_code == 404
    assert client.get(f"/api/jobs/{jid}/preview/9").status_code == 404
    # display names can't inject paths
    r = upload(client, p, name="..%2F..%2Fevil.mp4")
    assert r.status_code == 201 and r.json()["display_name"] == "evil.mp4"


def test_range_requests_for_seeking(client, tmp_path):
    p = make_clip(tmp_path / "c.mp4")
    jid = upload(client, p).json()["id"]
    work = client.data_dir / "jobs" / jid / "work"
    work.mkdir()
    (work / "working.mp4").write_bytes(p.read_bytes())
    r = client.get(f"/api/jobs/{jid}/media/working.mp4", headers={"Range": "bytes=100-199"})
    assert r.status_code == 206
    assert r.headers["content-range"].startswith("bytes 100-199/")
    assert len(r.content) == 100


def test_rotation_metadata_is_detected_and_applied(client, tmp_path):
    src = make_clip(tmp_path / "land.mp4", size="640x360")
    rot = make_rotated(src, tmp_path / "portrait.mp4", 90)
    job = upload(client, rot).json()
    assert job["source"]["rotation"] in (90, 270)
    assert (job["source"]["display_width"], job["source"]["display_height"]) == (360, 640)
    assert job["source"]["preview_size"] == [360, 640]
    # the preview really is upright-portrait (autorotation applied)
    import cv2

    img = cv2.imread(str(client.data_dir / "jobs" / job["id"] / "preview_0.jpg"))
    assert img.shape[:2] == (640, 360)


def test_vfr_detected_and_normalised_to_constant_rate(tmp_path):
    from fractions import Fraction

    from traffic_orchestra.media import count_frames, normalise, pick_h264_encoder, probe, target_fps, working_size

    v = make_vfr(tmp_path / "vfr.mp4", seconds=4)
    pr = probe(v)
    assert pr.variable_frame_rate is True
    fps = target_fps(pr, 30)
    w, h = working_size(pr.display_width, pr.display_height, 1280)
    out = tmp_path / "work.mp4"
    normalise(v, out, w, h, fps, pick_h264_encoder())
    n = count_frames(out)
    # constant rate: frames == duration * fps (within one frame)
    assert abs(n - pr.container_duration_s * float(fps)) <= 2
    pr2 = probe(out)
    assert pr2.variable_frame_rate is False
    assert Fraction(pr2.avg_fps_rational) == fps


def test_high_fps_is_capped_and_documented(tmp_path):
    from traffic_orchestra.media import probe, target_fps

    p = make_clip(tmp_path / "hfr.mp4", rate=60, seconds=1)
    assert float(target_fps(probe(p), 30)) == 30.0
    assert float(target_fps(probe(p), 60)) == 60.0
