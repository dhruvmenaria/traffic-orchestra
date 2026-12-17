"""Live reliability checks against a running server (real worker + model).

  python scripts/reliability_check.py cancel  samples/e18_lysaker_01.mp4
  python scripts/reliability_check.py start   samples/e18_lysaker_01.mp4     (prints job id; used for the restart test)
  python scripts/reliability_check.py status  JOB_ID
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import psutil
import requests

BASE = "http://127.0.0.1:8000"
LINE = {"a": [0.52, 0.45], "b": [0.64, 0.99], "label_a": "Towards camera", "label_b": "Away from camera"}


def upload(path: str) -> dict:
    p = Path(path)
    r = requests.post(f"{BASE}/api/uploads", data=p.read_bytes(), headers={"X-Filename": p.name}, timeout=300)
    r.raise_for_status()
    return r.json()


def worker_proc() -> psutil.Process | None:
    for pr in psutil.process_iter(["cmdline"]):
        cmd = " ".join(pr.info.get("cmdline") or [])
        if "traffic_orchestra" in cmd and cmd.rstrip().endswith("worker"):
            return pr
    return None


def cancel_test(path: str) -> None:
    job = upload(path)
    jid = job["id"]
    requests.post(f"{BASE}/api/jobs/{jid}/start", json={"analysis": {"line": LINE}}, timeout=30).raise_for_status()
    w = worker_proc()
    peak_rss = 0
    while True:
        j = requests.get(f"{BASE}/api/jobs/{jid}", timeout=10).json()
        if w:
            try:
                peak_rss = max(peak_rss, w.memory_info().rss)
            except psutil.Error:
                pass
        if j["stage"] == "detecting" and j["stage_progress"] > 0.25:
            break
        if j["status"] in ("completed", "failed"):
            print("job finished before cancel:", j["status"], j["message"])
            return
        time.sleep(0.3)
    t0 = time.time()
    print("cancel ->", requests.post(f"{BASE}/api/jobs/{jid}/cancel", timeout=10).json(), "at", j["message"])
    while True:
        j = requests.get(f"{BASE}/api/jobs/{jid}", timeout=10).json()
        if j["status"] != "processing":
            break
        time.sleep(0.1)
    dt = time.time() - t0
    jd = Path("data/jobs") / jid
    leftovers = sorted(str(p.relative_to(jd)) for p in jd.rglob("*") if p.is_file())
    health = requests.get(f"{BASE}/api/health", timeout=10).json()
    print(json.dumps({"job": jid, "final_status": j["status"], "message": j["message"], "seconds_to_stop": round(dt, 2),
                      "files_left": leftovers, "worker_alive": health.get("worker_alive"),
                      "worker_peak_rss_mb_during_detection": round(peak_rss / 1e6)}, indent=2))
    # the same worker must keep serving: restart the cancelled job and let it complete
    t1 = time.time()
    requests.post(f"{BASE}/api/jobs/{jid}/start", json={"analysis": {"line": LINE}}, timeout=30).raise_for_status()
    while True:
        j = requests.get(f"{BASE}/api/jobs/{jid}", timeout=10).json()
        if w:
            try:
                peak_rss = max(peak_rss, w.memory_info().rss)
            except psutil.Error:
                pass
        if j["status"] not in ("queued", "processing"):
            break
        time.sleep(0.5)
    print(json.dumps({"restarted_after_cancel": j["status"], "seconds": round(time.time() - t1, 1),
                      "headline": (j.get("result") or {}).get("headline"), "processing_fps": j.get("processing_fps"),
                      "worker_peak_rss_mb_full_job": round(peak_rss / 1e6)}, indent=2))


def start_only(path: str) -> None:
    job = upload(path)
    requests.post(f"{BASE}/api/jobs/{job['id']}/start", json={"analysis": {"line": LINE}}, timeout=30).raise_for_status()
    while True:
        j = requests.get(f"{BASE}/api/jobs/{job['id']}", timeout=10).json()
        if j["stage"] == "detecting":
            break
        time.sleep(0.3)
    print(job["id"])


if __name__ == "__main__":
    cmd, arg = sys.argv[1], sys.argv[2]
    if cmd == "cancel":
        cancel_test(arg)
    elif cmd == "start":
        start_only(arg)
    else:
        print(json.dumps({k: v for k, v in requests.get(f"{BASE}/api/jobs/{arg}", timeout=10).json().items()
                          if k in ("status", "message", "error", "stage")}, indent=2))
