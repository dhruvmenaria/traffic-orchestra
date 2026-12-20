"""Consistency checks for a finished job's outputs (used by tests and by `python -m traffic_orchestra verify`).

Checks only internal consistency and media validity - it cannot tell whether the counts are right.
"""

from __future__ import annotations

import csv
import json
from pathlib import Path

from .geometry import Scope, denormalise
from .pipeline import OUTPUT_FILES


def verify_job(job_dir: Path) -> list[dict]:
    out = job_dir / "outputs"
    checks: list[dict] = []

    def check(name: str, ok: bool, detail: str = "") -> None:
        checks.append({"check": name, "passed": bool(ok), "detail": detail})

    missing = [n for n in OUTPUT_FILES if not (out / n).exists()]
    check("all output files exist", not missing, f"missing: {missing}" if missing else f"{len(OUTPUT_FILES)} files")
    if missing:
        return checks
    summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
    manifest = json.loads((out / "run_manifest.json").read_text(encoding="utf-8"))
    timeline = json.loads((job_dir / "work" / "timeline.json").read_text(encoding="utf-8"))
    n, fps = summary["clip"]["frames"], summary["clip"]["fps"]
    duration = n / fps

    for vid in ("annotated.mp4", "comparison.mp4"):
        info = manifest["outputs"][vid]
        check(f"{vid}: duration = frames / fps", abs(info["duration_s"] - duration) <= 1.5 / fps,
              f"{info['duration_s']:.3f} s vs {duration:.3f} s")
        check(f"{vid}: every frame present", info["frames"] == n, f"{info['frames']} / {n}")
        check(f"{vid}: H.264 yuv420p, fast-start, decodes cleanly",
              info["codec"] == "h264" and info["pix_fmt"] == "yuv420p" and info["faststart"] and info["decodes_cleanly"],
              f"{info['codec']} {info['pix_fmt']} faststart={info['faststart']} clean={info['decodes_cleanly']}")

    with open(out / "events.csv", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    crossings = [r for r in rows if r["event_type"] == "crossing"]
    episodes = [r for r in rows if r["event_type"] == "stationary_episode"]
    times = [float(r["time_s"]) for r in crossings]
    check("crossing times inside the clip", all(0.0 <= t <= duration for t in times),
          f"{len(times)} events in [0, {duration:.2f}] s")
    lag = [float(r["counted_at_s"]) - float(r["time_s"]) for r in crossings]
    check("each crossing is counted at or after it happens (within 2 s)", all(-1e-6 <= x <= 2.0 for x in lag),
          f"count lag {min(lag, default=0):.2f}-{max(lag, default=0):.2f} s (deadband + confirmation)")
    check("counted_at_s = frame / fps", all(abs(float(r["counted_at_s"]) - int(r["frame"]) / fps) < 1e-3 for r in crossings))
    check("events.csv crossings = summary total", len(crossings) == summary["crossings"]["total"],
          f"{len(crossings)} vs {summary['crossings']['total']}")
    labels = summary["line"]["labels"]
    for d in ("a", "b"):
        csv_n = sum(1 for r in crossings if r["direction"] == d)
        json_n = summary["crossings"]["by_direction"][labels[d]]
        cls_n = sum(summary["crossings"]["by_direction_and_class"][labels[d]].values())
        tl_n = sum(arr[-1] for arr in timeline[f"crossings_{d}"].values())
        check(f"direction {d} ({labels[d]}): CSV = JSON = by-class sum = final timeline value",
              csv_n == json_n == cls_n == tl_n, f"csv {csv_n}, json {json_n}, classes {cls_n}, timeline {tl_n}")
    json_events = {(round(e["time_s"], 3), e["track_id"], e["direction"]) for e in summary["crossings"]["events"]}
    csv_events = {(round(float(r["time_s"]), 3), int(r["track_id"]), r["direction"]) for r in crossings}
    check("events.csv rows = summary.json events (time, track, direction)", json_events == csv_events,
          f"{len(csv_events ^ json_events)} mismatches")

    with open(out / "candidates.csv", encoding="utf-8") as fh:
        cands = list(csv.DictReader(fh))
    counted = {(round(float(r["time_s"]), 3), int(r["track_id"]), r["direction"]) for r in cands if r["status"] == "counted"}
    check("counted candidates = counted events", counted == csv_events, f"{len(counted)} counted candidates")
    check("every excluded candidate has a reason", all(r["reason"] for r in cands if r["status"] != "counted"),
          f"{sum(1 for r in cands if r['status'] != 'counted')} excluded")

    check("events.csv stationary episodes = summary", len(episodes) == summary["stationary"]["episodes"],
          f"{len(episodes)} vs {summary['stationary']['episodes']}")
    check("stationary episodes inside the clip and ordered",
          all(0 <= float(r["time_s"]) <= float(r["end_time_s"]) <= duration + 1e-6 for r in episodes),
          f"{len(episodes)} episodes")
    check("stationary time <= episode span",
          all(float(r["duration_s"]) <= float(r["end_time_s"]) - float(r["time_s"]) + 2.0 / fps for r in episodes),
          "time accrues only while observed and stationary")

    # Scope (region minus exclusion zones) must be applied consistently.
    w, h = summary["clip"]["width"], summary["clip"]["height"]
    scope = Scope.make([denormalise(p, w, h) for p in summary.get("region_norm") or []],
                       [[denormalise(p, w, h) for p in z] for z in summary.get("exclusions_norm") or []])
    bad = [r for r in crossings if not scope.contains((float(r["x_px"]), float(r["y_px"])))]
    check("every counted crossing point is in scope", not bad,
          f"{len(bad)} outside" if bad else ("region/exclusions applied" if scope.active else "no region or exclusions"))
    ov_path = job_dir / "work" / "overlay.json"
    if ov_path.exists():
        ov = json.loads(ov_path.read_text(encoding="utf-8"))
        vis = [sum(timeline["visible"][c][f] for c in timeline["visible"]) for f in range(n)]
        in_scope = [sum(1 for r in ov["frames"][f] if r[6] and r[1] in timeline["visible"]) for f in range(n)]
        check("tracks in view = in-scope overlay rows, every frame", vis == in_scope,
              f"peak {max(vis, default=0)} in view")
    return checks


def format_report(checks: list[dict]) -> str:
    lines = [f"[{'PASS' if c['passed'] else 'FAIL'}] {c['check']}" + (f"  ({c['detail']})" if c["detail"] else "")
             for c in checks]
    passed = sum(c["passed"] for c in checks)
    lines.append(f"{passed}/{len(checks)} checks passed")
    return "\n".join(lines)
