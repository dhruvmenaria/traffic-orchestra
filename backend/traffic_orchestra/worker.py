"""Separate worker process: claims one queued job at a time; the detector is loaded once per process.

Run standalone with ``python -m traffic_orchestra worker`` or let ``serve`` spawn it.
"""

from __future__ import annotations

import gc
import json
import logging
import os
import signal
import sys
import time
import traceback
from pathlib import Path

from .config import Settings, get_settings
from .db import JobStore
from .detector import Detector, ModelUnavailable, RFDETRNanoDetector
from .media import Cancelled, MediaError, pick_h264_encoder
from .pipeline import Progress, run_full
from .schemas import AnalysisConfig, RenderConfig

log = logging.getLogger("traffic_orchestra.worker")


def _pid_alive(pid: int) -> bool:
    import psutil

    try:
        return psutil.Process(pid).is_running()
    except psutil.Error:
        return False


class SingleInstanceLock:
    """OS-level exclusive lock so only one worker processes jobs (one job at a time by design)."""

    def __init__(self, path: Path):
        self.path = path
        self.fh = None

    def acquire(self) -> bool:
        self.fh = open(self.path, "a+")
        try:
            if os.name == "nt":
                import msvcrt

                self.fh.seek(0)
                msvcrt.locking(self.fh.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(self.fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            self.fh.close()
            self.fh = None
            return False
        self.fh.seek(0)
        self.fh.truncate()
        self.fh.write(str(os.getpid()))
        self.fh.flush()
        return True


class Worker:
    def __init__(self, settings: Settings):
        self.s = settings
        self.store = JobStore(settings.db_path)
        self._detector: Detector | None = None
        self.encoder = pick_h264_encoder()
        self._stop = False

    def detector(self) -> Detector:
        if self._detector is None:
            log.info("Loading RF-DETR Nano (device=%s)...", self.s.device)
            self._detector = RFDETRNanoDetector(self.s.device)
            log.info("Detector ready: %s", json.dumps(self._detector.describe()))
        return self._detector

    def stop(self, *_):
        self._stop = True

    def run_forever(self, poll_s: float = 0.5) -> None:
        n = self.store.mark_interrupted("Interrupted: the worker restarted while this job was processing.")
        if n:
            log.warning("Marked %d interrupted job(s)", n)
        log.info("Worker %d ready (encoder=%s)", os.getpid(), self.encoder)
        parent = int(os.environ.get("TO_PARENT_PID", "0") or 0)
        while not self._stop:
            if parent and not _pid_alive(parent):
                log.warning("Parent process %d is gone; worker exiting", parent)
                return
            job = self.store.claim_next(os.getpid())
            if job is None:
                time.sleep(poll_s)
                continue
            self.process(job)

    def process(self, job: dict) -> None:
        jid = job["id"]
        job_dir = self.s.jobs_dir / jid
        handler = logging.FileHandler(job_dir / "job.log", encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
        logging.getLogger().addHandler(handler)
        log.info("Job %s started (task=%s)", jid, job.get("task"))

        def report(stage: str, overall: float, frac: float, message: str) -> None:
            self.store.update(jid, stage=stage, progress=round(overall, 4), stage_progress=round(frac, 4), message=message)

        def cancel() -> bool:
            return self.store.cancel_requested(jid)

        t0 = time.time()
        try:
            cfg = AnalysisConfig.model_validate(job["analysis_config"])
            rc = RenderConfig.model_validate(job.get("render_config") or {})
            result = run_full(job_dir, job["source_meta"], cfg, rc, encoder=self.encoder,
                              max_frames=self.s.max_decoded_frames, min_free_mb=self.s.min_free_disk_mb,
                              get_detector=self.detector, prog=Progress(report), cancel=cancel, task=job.get("task") or "full")
            self.store.update(jid, status="completed", stage=None, progress=1.0, message="Completed", result=result,
                              finished_at=time.time(), processing_fps=result.get("processing_fps"))
            log.info("Job %s completed in %.1fs", jid, time.time() - t0)
        except Cancelled:
            self.store.update(jid, status="cancelled", message="Cancelled by user", finished_at=time.time())
            log.info("Job %s cancelled", jid)
        except (MediaError, ModelUnavailable) as exc:
            self.store.update(jid, status="failed", message=str(exc), error=str(exc), finished_at=time.time())
            log.error("Job %s failed: %s", jid, exc)
        except MemoryError:
            msg = "Ran out of memory. Try a lower working resolution or detector resolution."
            self.store.update(jid, status="failed", message=msg, error=msg, finished_at=time.time())
            log.exception("Job %s out of memory", jid)
        except Exception as exc:  # unexpected: keep the traceback in job.log, show a short message
            msg = f"Unexpected error: {type(exc).__name__}: {str(exc)[:300]}"
            self.store.update(jid, status="failed", message=msg, error=msg, finished_at=time.time())
            log.error("Job %s crashed:\n%s", jid, traceback.format_exc())
        finally:
            logging.getLogger().removeHandler(handler)
            handler.close()
            gc.collect()


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    s = get_settings()
    lock = SingleInstanceLock(s.data_dir / "worker.lock")
    if not lock.acquire():
        log.error("Another worker is already running for %s", s.data_dir)
        return 2
    w = Worker(s)
    signal.signal(signal.SIGINT, w.stop)
    signal.signal(signal.SIGTERM, w.stop)
    if os.environ.get("TO_PRELOAD_MODEL", "1") == "1":
        try:
            w.detector()
        except ModelUnavailable as exc:
            log.error("%s", exc)  # jobs will fail with this message; keep serving so the UI can show it
    w.run_forever()
    return 0


if __name__ == "__main__":
    sys.exit(main())
