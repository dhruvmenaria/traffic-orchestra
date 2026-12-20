"""Command-line entry point.

  python -m traffic_orchestra serve            API + embedded worker (+ built frontend if present)
  python -m traffic_orchestra worker           worker only
  python -m traffic_orchestra process VIDEO --line x1,y1,x2,y2 [...]   headless end-to-end run
"""

from __future__ import annotations

import argparse
import json
import logging
import shutil
import sys
from pathlib import Path


def _serve(args) -> int:
    import uvicorn

    from .api import create_app
    from .config import get_settings

    s = get_settings()
    app = create_app(s)
    uvicorn.run(app, host=args.host or s.host, port=args.port or s.port, log_level="info")
    return 0


def _process(args) -> int:
    """Headless run through the same pipeline the worker uses (handy for scripted demos and integration tests)."""
    from .config import get_settings
    from .db import JobStore
    from .media import check_decodable, probe, pick_h264_encoder
    from .pipeline import Progress, run_full, sha256_file
    from .schemas import AnalysisConfig, LineConfig, RenderConfig
    from .worker import Worker

    s = get_settings()
    src = Path(args.video).resolve()
    pr = probe(src)
    check_decodable(src)
    store = JobStore(s.db_path)
    meta = {"probe": pr.to_dict(), "sha256": sha256_file(src), "stored_name": "source" + src.suffix.lower(),
            "display_name": src.name}
    jid = store.create(src.name, meta)
    jd = s.jobs_dir / jid
    jd.mkdir(parents=True)
    shutil.copy2(src, jd / meta["stored_name"])
    x1, y1, x2, y2 = (float(v) for v in args.line.split(","))
    region = None
    if args.region:
        vals = [float(v) for v in args.region.split(",")]
        region = list(zip(vals[0::2], vals[1::2]))
    exclusions = []
    for z in args.exclude or []:
        vals = [float(v) for v in z.split(",")]
        exclusions.append(list(zip(vals[0::2], vals[1::2])))
    cfg = AnalysisConfig(line=LineConfig(a=(x1, y1), b=(x2, y2), label_a=args.label_a, label_b=args.label_b), region=region,
                         exclusions=exclusions,
                         detector_resolution=args.detector_resolution, working_max_side=args.working_max_side,
                         confidence=args.confidence)
    rc = RenderConfig(heatmap=args.heatmap)
    store.update(jid, status="processing", task="full", analysis_config=cfg.model_dump(), render_config=rc.model_dump())

    def report(stage, overall, frac, message):
        print(f"\r[{overall * 100:5.1f}%] {stage:<11} {message[:90]:<90}", end="", flush=True)

    w = Worker.__new__(Worker)
    w.s, w.store, w._detector, w.encoder = s, store, None, pick_h264_encoder()
    result = run_full(jd, meta, cfg, rc, encoder=w.encoder, max_frames=s.max_decoded_frames, min_free_mb=s.min_free_disk_mb,
                      get_detector=w.detector, prog=Progress(report), cancel=lambda: False)
    store.update(jid, status="completed", progress=1.0, result=result, message="Completed (CLI)")
    print()
    print(json.dumps({"job_id": jid, "outputs": str(jd / "outputs"), **result}, indent=2))
    return 0


def _rerun(args) -> int:
    """Re-run a stored job with its saved settings. Detections and the working copy are reused if unchanged."""
    from .config import get_settings
    from .db import JobStore
    from .media import pick_h264_encoder
    from .pipeline import Progress, run_full
    from .schemas import AnalysisConfig, RenderConfig
    from .worker import Worker

    s = get_settings()
    store = JobStore(s.db_path)
    job = store.get(args.job_id)
    if job is None:
        print("no such job", file=sys.stderr)
        return 1
    cfg = AnalysisConfig.model_validate(job["analysis_config"])
    rc = RenderConfig.model_validate(job.get("render_config") or {})
    w = Worker.__new__(Worker)
    w.s, w.store, w._detector, w.encoder = s, store, None, pick_h264_encoder()

    def report(stage, overall, frac, message):
        print(f"\r[{overall * 100:5.1f}%] {stage:<11} {message[:90]:<90}", end="", flush=True)

    result = run_full(s.jobs_dir / job["id"], job["source_meta"], cfg, rc, encoder=w.encoder, max_frames=s.max_decoded_frames,
                      min_free_mb=s.min_free_disk_mb, get_detector=w.detector, prog=Progress(report), cancel=lambda: False,
                      task="rerun")
    store.update(job["id"], status="completed", progress=1.0, result=result)
    print()
    print(json.dumps(result, indent=2))
    return 0


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    p = argparse.ArgumentParser(prog="traffic_orchestra")
    sub = p.add_subparsers(dest="cmd", required=True)
    sv = sub.add_parser("serve")
    sv.add_argument("--host")
    sv.add_argument("--port", type=int)
    sub.add_parser("worker")
    pr = sub.add_parser("process")
    pr.add_argument("video")
    pr.add_argument("--line", required=True, help="normalised x1,y1,x2,y2")
    pr.add_argument("--region", help="normalised x1,y1,x2,y2,x3,y3,...")
    pr.add_argument("--exclude", action="append",
                    help="exclusion zone, normalised x1,y1,x2,y2,x3,y3,... (repeat for several zones)")
    pr.add_argument("--label-a", default="Direction A")
    pr.add_argument("--label-b", default="Direction B")
    pr.add_argument("--detector-resolution", type=int, default=384)
    pr.add_argument("--working-max-side", type=int, default=1280)
    pr.add_argument("--confidence", type=float, default=0.30)
    pr.add_argument("--heatmap", action="store_true")
    rr = sub.add_parser("rerun")
    rr.add_argument("job_id")
    vf = sub.add_parser("verify", help="check a finished job's outputs for internal consistency")
    vf.add_argument("job", help="job id (in TO_DATA_DIR) or a job directory path")
    args = p.parse_args(argv)
    if args.cmd == "serve":
        return _serve(args)
    if args.cmd == "rerun":
        return _rerun(args)
    if args.cmd == "verify":
        from .config import get_settings
        from .verify import format_report, verify_job

        jd = Path(args.job)
        if not jd.is_dir():
            jd = get_settings().jobs_dir / args.job
        checks = verify_job(jd)
        print(format_report(checks))
        return 0 if all(c["passed"] for c in checks) else 1
    if args.cmd == "worker":
        from .worker import main as worker_main

        return worker_main()
    return _process(args)


if __name__ == "__main__":
    sys.exit(main())
