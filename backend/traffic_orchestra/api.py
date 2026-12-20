"""FastAPI application: uploads, job control, progress polling, media and downloads."""

from __future__ import annotations

import logging
import os
import re
import shutil
import subprocess
import sys
import threading
import unicodedata
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import unquote

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from . import APP_NAME, __version__
from .config import Settings, get_settings
from .db import JobStore
from .media import MediaError, check_decodable, extract_frame, ffmpeg_version, pick_h264_encoder, probe, working_size
from .pipeline import OUTPUT_FILES, remove_job_dir, sha256_file
from .schemas import AnalysisConfig, JobCreate, ReanalyseRequest, RenderConfig, RerenderRequest

log = logging.getLogger("traffic_orchestra.api")
JOB_ID = re.compile(r"^[0-9a-f]{16}$")
PREVIEW_POSITIONS = (0.1, 0.3, 0.5, 0.7, 0.9)
DATA_FILES = {"overlay.json": "work/overlay.json", "timeline.json": "work/timeline.json",
              "summary.json": "outputs/summary.json", "manifest.json": "outputs/run_manifest.json"}
MEDIA_TYPES = {".mp4": "video/mp4", ".csv": "text/csv", ".json": "application/json", ".png": "image/png", ".jpg": "image/jpeg"}


def safe_display_name(name: str) -> str:
    """Display-only label. Never used to build a path."""
    base = re.split(r"[\\/]", name or "")[-1]
    base = unicodedata.normalize("NFKC", base)
    base = "".join(ch for ch in base if ch.isprintable() and ch not in '<>:"|?*')
    return base.strip()[:100] or "video"


class WorkerSupervisor:
    """Keeps one worker child process alive while the API runs."""

    def __init__(self, settings: Settings):
        self.s = settings
        self.proc: subprocess.Popen | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.restarts = 0
        self.log_path = settings.data_dir / "worker.log"

    def _spawn(self) -> None:
        env = os.environ.copy()
        env["PYTHONUNBUFFERED"] = "1"
        env["TO_PARENT_PID"] = str(os.getpid())  # the worker exits if the API process disappears
        logf = open(self.log_path, "a", encoding="utf-8")
        self.proc = subprocess.Popen([sys.executable, "-m", "traffic_orchestra", "worker"], env=env, stdout=logf,
                                     stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
        logf.close()
        log.info("Worker started (pid %s)", self.proc.pid)

    def start(self) -> None:
        self._spawn()
        self._thread = threading.Thread(target=self._watch, daemon=True)
        self._thread.start()

    def _watch(self) -> None:
        backoff = 2.0
        while not self._stop.wait(2.0):
            if self.proc is not None and self.proc.poll() is not None:
                code = self.proc.returncode
                if code == 2:  # another worker holds the lock: do not fight it
                    log.warning("Worker exited: another worker is running")
                    return
                log.warning("Worker exited with code %s; restarting in %.0fs", code, backoff)
                if self._stop.wait(backoff):
                    return
                self.restarts += 1
                backoff = min(60.0, backoff * 2)
                self._spawn()

    def alive(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def stop(self) -> None:
        self._stop.set()
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.proc.kill()


def create_app(settings: Settings | None = None) -> FastAPI:
    s = settings or get_settings()
    store = JobStore(s.db_path)
    uploads_dir = s.data_dir / "uploads"
    uploads_dir.mkdir(parents=True, exist_ok=True)
    supervisor = WorkerSupervisor(s) if s.embedded_worker else None

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        # Stale partial uploads from a previous run are garbage.
        for p in uploads_dir.glob("*.part"):
            p.unlink(missing_ok=True)
        if supervisor:
            # No worker is running yet, so anything still 'processing' was interrupted.
            store.mark_interrupted("Interrupted: the application restarted while this job was processing.")
            supervisor.start()
        yield
        if supervisor:
            supervisor.stop()

    app = FastAPI(title=APP_NAME, version=__version__, lifespan=lifespan)

    def job_or_404(jid: str) -> dict:
        if not JOB_ID.match(jid):
            raise HTTPException(404, "Job not found")
        job = store.get(jid)
        if job is None:
            raise HTTPException(404, "Job not found")
        return job

    def job_dir(jid: str) -> Path:
        return s.jobs_dir / jid

    def public(job: dict) -> dict:
        jd = job_dir(job["id"])
        meta = job.get("source_meta") or {}
        outputs = {n: (jd / "outputs" / n).exists() for n in OUTPUT_FILES}
        return {
            "id": job["id"], "status": job["status"], "task": job.get("task"), "stage": job.get("stage"),
            "progress": job.get("progress") or 0.0, "stage_progress": job.get("stage_progress") or 0.0,
            "message": job.get("message"), "error": job.get("error"), "display_name": job["display_name"],
            "created_at": job["created_at"], "updated_at": job["updated_at"], "started_at": job.get("started_at"),
            "finished_at": job.get("finished_at"), "cancel_requested": bool(job.get("cancel_requested")),
            "source": {k: meta.get("probe", {}).get(k) for k in (
                "container_duration_s", "display_width", "display_height", "avg_fps", "variable_frame_rate", "rotation",
                "codec", "has_audio", "size_bytes")} | {"sha256": meta.get("sha256"), "preview_size": meta.get("preview_size")},
            "previews": [f"/api/jobs/{job['id']}/preview/{i}" for i in range(meta.get("previews", 0))],
            "analysis_config": job.get("analysis_config"), "render_config": job.get("render_config"),
            "result": job.get("result"), "processing_fps": job.get("processing_fps"),
            "outputs": outputs, "has_working": (jd / "work" / "working.mp4").exists(),
            "has_overlay": (jd / "work" / "overlay.json").exists(),
        }

    # ------------------------------------------------------------------ meta
    tool_cache: dict = {}

    def tool_info() -> dict:
        # FFmpeg does not change while the app runs; probe it once instead of on every health poll.
        if not tool_cache:
            try:
                tool_cache.update(ffmpeg=ffmpeg_version(), h264_encoder=pick_h264_encoder())
            except MediaError as exc:
                return {"ffmpeg_error": str(exc)}
        return dict(tool_cache)

    @app.get("/api/health")
    def health():
        info = {"app": APP_NAME, "version": __version__, "worker": "embedded" if supervisor else "external"}
        info.update(tool_info())
        if supervisor:
            info["worker_alive"] = supervisor.alive()
            info["worker_restarts"] = supervisor.restarts
        info["free_disk_gb"] = round(shutil.disk_usage(s.data_dir).free / 1e9, 1)
        return info

    @app.get("/api/config")
    def config():
        return {
            "limits": {"max_upload_mb": s.max_upload_mb, "max_duration_s": s.max_duration_s,
                       "max_source_side": s.max_source_side, "max_decoded_frames": s.max_decoded_frames},
            "defaults": {"render": RenderConfig().model_dump(),
                         "analysis": {k: v.default for k, v in AnalysisConfig.model_fields.items() if k not in ("line", "region", "exclusions")}},
        }

    # ------------------------------------------------------------------ upload
    @app.post("/api/uploads", status_code=201)
    async def upload(request: Request, x_filename: str = Header(..., max_length=500)):
        name = safe_display_name(unquote(x_filename))  # the browser URL-encodes (headers must be Latin-1)
        ext = Path(name).suffix.lower()
        if ext not in (".mp4", ".mov"):
            raise HTTPException(400, "Only MP4 or MOV files are accepted.")
        limit = s.max_upload_mb * 1024 * 1024
        declared = request.headers.get("content-length")
        if declared and declared.isdigit() and int(declared) > limit:
            raise HTTPException(413, f"File is larger than the {s.max_upload_mb} MB limit.")
        free = shutil.disk_usage(s.data_dir).free
        if free < (int(declared or 0) + s.min_free_disk_mb * 1024 * 1024):
            raise HTTPException(507, "Not enough free disk space to accept this upload.")
        part = uploads_dir / f"{uuid.uuid4().hex}.part"
        size = 0
        try:
            with open(part, "wb") as fh:
                async for chunk in request.stream():
                    size += len(chunk)
                    if size > limit:
                        raise HTTPException(413, f"File is larger than the {s.max_upload_mb} MB limit.")
                    fh.write(chunk)
            if size == 0:
                raise HTTPException(400, "Empty upload.")
            meta = await run_in_threadpool(_inspect, part, ext, name)
        except HTTPException:
            part.unlink(missing_ok=True)
            raise
        except MediaError as exc:
            part.unlink(missing_ok=True)
            raise HTTPException(422, str(exc))
        except Exception:
            part.unlink(missing_ok=True)
            raise
        jid = store.create(name, meta)
        jd = job_dir(jid)
        jd.mkdir(parents=True)
        os.replace(part, jd / meta["stored_name"])
        try:
            await run_in_threadpool(_make_previews, jd, meta)
        except MediaError as exc:
            store.update(jid, status="failed", error=str(exc), message=str(exc))
        meta = store.get(jid)["source_meta"]  # type: ignore[index]
        return public(store.get(jid))  # type: ignore[arg-type]

    def _inspect(path: Path, ext: str, name: str) -> dict:
        pr = probe(path)
        if pr.container_duration_s > s.max_duration_s + 0.5:
            raise MediaError(f"The clip is {pr.container_duration_s:.1f} s long; the limit is {s.max_duration_s:g} s. Trim it first.")
        if max(pr.display_width, pr.display_height) > s.max_source_side:
            raise MediaError(f"Resolution {pr.display_width}x{pr.display_height} exceeds the {s.max_source_side}px limit.")
        check_decodable(path)
        return {"probe": pr.to_dict(), "sha256": sha256_file(path), "stored_name": f"source{ext}", "display_name": name}

    def _make_previews(jd: Path, meta: dict) -> None:
        pr = meta["probe"]
        w, h = working_size(pr["display_width"], pr["display_height"], 1280)
        n = 0
        for i, frac in enumerate(PREVIEW_POSITIONS):
            extract_frame(jd / meta["stored_name"], jd / f"preview_{i}.jpg", pr["container_duration_s"] * frac, w, h)
            n += 1
        meta["previews"] = n
        meta["preview_size"] = [w, h]
        store.update(jd.name, source_meta=meta)

    # ------------------------------------------------------------------ jobs
    @app.get("/api/jobs")
    def list_jobs():
        return [public(j) for j in store.list()]

    @app.get("/api/jobs/{jid}")
    def get_job(jid: str):
        return public(job_or_404(jid))

    def _enqueue(jid: str, task: str, analysis: dict | None, render: dict | None):
        job = job_or_404(jid)
        if job["status"] in ("queued", "processing"):
            raise HTTPException(409, "This job is already queued or processing.")
        if task != "full" and not (job_dir(jid) / "work" / "tracks.jsonl").exists():
            raise HTTPException(409, "No previous detections to reuse; start a full run.")
        if not store.enqueue(jid, task, analysis, render):
            raise HTTPException(409, "Could not queue the job.")
        return public(store.get(jid))  # type: ignore[arg-type]

    @app.post("/api/jobs/{jid}/start")
    def start(jid: str, body: JobCreate):
        job = job_or_404(jid)
        if job["status"] == "failed" and not (job.get("source_meta") or {}).get("previews"):
            raise HTTPException(409, "This upload failed validation; upload another file.")
        return _enqueue(jid, "full", body.analysis.model_dump(), body.render.model_dump())

    @app.post("/api/jobs/{jid}/reanalyse")
    def reanalyse(jid: str, body: ReanalyseRequest):
        return _enqueue(jid, "reanalyse", body.analysis.model_dump(), body.render.model_dump())

    @app.post("/api/jobs/{jid}/rerender")
    def rerender(jid: str, body: RerenderRequest):
        return _enqueue(jid, "rerender", None, body.render.model_dump())

    @app.post("/api/jobs/{jid}/cancel")
    def cancel(jid: str):
        job_or_404(jid)
        status = store.request_cancel(jid)
        return {"status": status}

    @app.delete("/api/jobs/{jid}")
    def delete(jid: str):
        job = job_or_404(jid)
        if job["status"] in ("queued", "processing"):
            raise HTTPException(409, "Cancel the job before deleting it.")
        jd = job_dir(jid)
        if jd.exists():
            remove_job_dir(jd, s.jobs_dir)
        store.delete(jid)
        return {"deleted": jid}

    # ------------------------------------------------------------------ files (allowlisted names only)
    @app.get("/api/jobs/{jid}/preview/{index}")
    def preview(jid: str, index: int):
        job_or_404(jid)
        if not 0 <= index < len(PREVIEW_POSITIONS):
            raise HTTPException(404)
        p = job_dir(jid) / f"preview_{index}.jpg"
        if not p.exists():
            raise HTTPException(404)
        return FileResponse(p, media_type="image/jpeg")

    @app.get("/api/jobs/{jid}/media/working.mp4")
    def working(jid: str):
        job_or_404(jid)
        p = job_dir(jid) / "work" / "working.mp4"
        if not p.exists():
            raise HTTPException(404, "Working copy not available yet")
        return FileResponse(p, media_type="video/mp4")

    @app.get("/api/jobs/{jid}/data/{name}")
    def data(jid: str, name: str):
        job_or_404(jid)
        rel = DATA_FILES.get(name)
        if rel is None:
            raise HTTPException(404)
        p = job_dir(jid) / rel
        if not p.exists():
            raise HTTPException(404)
        return FileResponse(p, media_type="application/json", headers={"Cache-Control": "no-store"})

    @app.get("/api/jobs/{jid}/files/{name}")
    def files(jid: str, name: str, download: int = 0):
        job = job_or_404(jid)
        if name not in OUTPUT_FILES:
            raise HTTPException(404)
        p = job_dir(jid) / "outputs" / name
        if not p.exists():
            raise HTTPException(404, "Not available")
        stem = Path(job["display_name"]).stem
        stem = re.sub(r"[^A-Za-z0-9._-]+", "_", stem)[:60] or "video"
        headers = {"Cache-Control": "no-store"}
        if download:
            headers["Content-Disposition"] = f'attachment; filename="traffic-orchestra_{stem}_{name}"'
        return FileResponse(p, media_type=MEDIA_TYPES.get(p.suffix, "application/octet-stream"), headers=headers)

    @app.exception_handler(MediaError)
    async def media_error(_req, exc: MediaError):
        return JSONResponse({"detail": str(exc)}, status_code=422)

    # ------------------------------------------------------------------ built frontend (optional)
    if s.frontend_dir.exists() and (s.frontend_dir / "index.html").exists():
        app.mount("/", StaticFiles(directory=s.frontend_dir, html=True), name="frontend")

    app.state.settings = s
    app.state.store = store
    app.state.supervisor = supervisor
    return app
