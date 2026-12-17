# Traffic Orchestra

Traffic Orchestra turns a short traffic clip from a fixed camera into a measured, annotated analysis.
It detects vehicles with **RF-DETR Nano** and tracks them with **ByteTrack**. It then counts crossings of a line you
draw, in each direction and by class, and estimates which vehicles are stationary and where image space is occupied.
The results are exported as side-by-side and annotated MP4s, a CSV, JSON and a heatmap.

Everything runs on your computer. No cloud service, paid API or LLM is involved.

![Comparison export: original and annotated views with live counters and the crossing score](demo/e18_lysaker_02/preview.jpg)

> Demo outputs for public-domain footage are in [`demo/e18_lysaker_02/`](demo/e18_lysaker_02/).

## What it measures (and what it doesn't)

| Measure | Definition |
|---|---|
| **Line crossings** | A tracked box's anchor (bottom-centre) moves from one side of the **finite** segment you drew to the other. The first side a track is seen on is never counted. A deadband (0.6% of the frame diagonal) and a 0.1 s confirmation suppress jitter. A later crossing in the opposite direction is a new event. Two tracker artefacts are removed: a box that jumps across the line and back within 1 s, and two tracks crossing together at the same spot (two boxes on one vehicle). |
| **Direction A / B** | A is the cyan arrow drawn in the editor, B the violet one. You can rename both. |
| **Tracks in view** | Tracks with a confirmed ID in the current frame (inside the region, if one is set). **These are not unique real-world vehicles.** |
| **Stationary estimate** | The smoothed anchor moves ≤ 0.08 box-heights per 1 s window; an episode ends only above 2× that. Time accumulates in video time and stops while the track is missing. It under-estimates stopped time by up to one window. Camera drift and shake are estimated from the background and removed first (switchable under *Advanced*). Boxes cut off by the frame edge are measured from their free edges. A stop of the same track that briefly passing traffic interrupted is joined back together. **Episodes are not vehicles:** an ID switch can split one stop across several IDs. On small, distant vehicles it **can't tell stopped from crawling** below about 0.1 box-heights/s. **It does not indicate engine idling or parking.** |
| **Heatmap** | Cumulative **image-space occupancy**: vehicle-seconds of anchors per cell, smoothed and scaled to the 99th percentile. **It is not traffic density, speed or risk.** Perspective makes distant areas look denser. |

Not provided: speeds (no calibration), licence plates, faces, accident prediction or live monitoring.
The app analyses **uploaded videos**. On-screen it says "processing" and "playback", never "live".

**Known failure modes**
- Occlusion can split one vehicle into several track IDs, or swap IDs, so a crossing can be missed or double-counted.
- COCO classes are coarse: vans and cars with trailers often come out as "truck".
- Small, distant vehicles may be missed at the default detector size.
- The app assumes a fixed camera. It estimates camera motion and warns when it finds any: a notice for slow drift, and "treat everything as approximate" for panning or handheld footage. Only the stationary estimate is compensated. The counting line stays fixed to the image, not the road.

See [RESEARCH.md](RESEARCH.md) §9–9c for what was found on real footage: a motorway clip and a signalised intersection.
- When placing the line, don't end it where vehicles queue and overlap, and keep it off adjacent roads you don't want to count.

## Quick start — Windows (PowerShell)

Prerequisites: [uv](https://docs.astral.sh/uv/getting-started/installation/), Node.js 20+, and FFmpeg on PATH
(`winget install Gyan.FFmpeg`).

```powershell
cd traffic-orchestra
.\scripts\setup.ps1      # .venv with Python 3.12 + pinned CPU deps (uv.lock), builds the web UI
.\scripts\run.ps1        # http://127.0.0.1:8000
```

The first processing run downloads the RF-DETR Nano weights: 349 MB, MD5-checked, saved to `.\models`.

## Quick start — Linux / macOS

```bash
cd traffic-orchestra
./scripts/setup.sh       # needs uv, Node 20+, ffmpeg (sudo apt install ffmpeg)
./scripts/run.sh         # http://127.0.0.1:8000
```

**Without uv:** create a Python 3.12 virtual environment, then:

```bash
pip install -r requirements.txt
pip install -e . --no-deps
cd frontend && npm ci && npm run build
```

## Optional GPU (NVIDIA)

The CPU build is the default. To use CUDA wheels in the same environment:

```powershell
.\scripts\enable-gpu.ps1                 # installs torch/torchvision from the cu130 index
$env:TO_DEVICE = "cuda"; .\scripts\run.ps1
```

On Linux, run `uv pip install --python .venv/bin/python --reinstall torch torchvision --index-url https://download.pytorch.org/whl/cu130`.
Don't run `uv sync` afterwards, because it restores the locked CPU wheels. That is also how to go back to CPU:
`uv sync --frozen`.

GPU was tested with torch 2.14.1+cu130 on an RTX 2050 (4 GB). On a 30 s 720p clip, detection and tracking ran at
25 frames/s, against about 3.5 frames/s on a 6-core i5 CPU.

## Using it

1. **Upload** an MP4 or MOV (≤ 60 s, ≤ 500 MB). The app checks that it is real media, then shows its duration,
   resolution, frame rate (flagging variable rates), codec and any rotation.
2. **Draw the counting line** on one of five representative frames. Click twice, or drag. Drag the handles to adjust,
   or focus a handle and nudge it with the arrow keys. **Name both directions** and use *Swap directions* if needed.
   Keep the line on the road you want to count: an endpoint that reaches an adjacent road will count that road too.
3. Optionally **draw a region**: click the corners, then click the first corner to close it.
4. **Settings:** detection confidence, detector input size (384, 512 or 576) and working resolution are the main
   ones. The stationary threshold, frame-rate cap, deadband, confirmation time and camera-motion compensation are under *Advanced*.
5. **Start processing.** Progress shows each stage: normalise, detect & track, measure, render, export.
   Cancel stops the worker within a fraction of a second.
6. **Results:**
   - Original and annotated playback side by side, always synchronised.
   - Overlay toggles: boxes, labels, trails, line, region, heatmap. They apply instantly in the browser.
   - Statistics that follow the playback time, plus a final summary.
   - The **crossing score**: one lane per direction and one note per crossing. Click a note to jump to it.
   - Keyboard: <kbd>Space</kbd> play/pause, <kbd>←</kbd>/<kbd>→</kbd> step one frame, <kbd>Shift</kbd> plus arrow moves 1 s.
7. **Edit and re-run.** Changing the line, region or thresholds re-uses cached detections, so it only re-measures
   and re-renders. Changing only the overlays enables *Re-render exports*.
8. **Download** `comparison.mp4`, `annotated.mp4`, `events.csv`, `summary.json`, `heatmap.png` and `run_manifest.json`.
   *Jobs → Delete* removes all of a job's files.

### Outputs

| File | Contents |
|---|---|
| `comparison.mp4` | 1920×1080 H.264 (yuv420p, fast-start). Original and annotated views, with counters that update as crossings happen, never final totals early. |
| `annotated.mp4` | The working resolution with overlays and a small counter display |
| `events.csv` | One row per crossing (time, frame, track, stable class, direction) and per stationary episode |
| `summary.json` | Totals by direction and class, events, stationary episodes, track statistics, diagnostics, the definitions above, limitations |
| `heatmap.png` | Cumulative occupancy over a representative frame, with a legend |
| `run_manifest.json` | Source SHA-256, input metadata, model, checkpoint MD5, dependency versions, settings, resolutions, timings, source/working/processing frame rates, verification of both videos |

**Audio is omitted** from all exports, and in-app playback is muted. Exports play at real time (1×).
"Processing frames/s" means analysis speed, which is unrelated to playback.

## Configuration (environment variables)

| Variable | Default | |
|---|---|---|
| `TO_DATA_DIR` | `./data` | Jobs, the SQLite database and logs. Every job lives in `data/jobs/<id>/` |
| `TO_MODELS_DIR` | `./models` | RF-DETR weight cache (sets `RF_HOME`) |
| `TO_DEVICE` | `auto` | `auto`, `cpu` or `cuda` |
| `TO_HOST` / `TO_PORT` | `127.0.0.1` / `8000` | Bound to localhost only |
| `TO_MAX_UPLOAD_MB` | 500 | Upload limit |
| `TO_MAX_DURATION_S` | 60 | Clip length limit |
| `TO_MAX_SOURCE_SIDE` | 3840 | Largest accepted source dimension |
| `TO_MAX_DECODED_FRAMES` | 3600 | Limit on frames after normalisation |
| `TO_MIN_FREE_DISK_MB` | 1024 | Uploads and jobs are refused below this |
| `TO_EMBEDDED_WORKER` | 1 | Set to 0 and run `python -m traffic_orchestra worker` separately |

### Headless use

```powershell
.\.venv\Scripts\python.exe -m traffic_orchestra process samples\e18_lysaker_02.mp4 --line 0.53,0.49,0.64,0.99 --label-a "Towards camera" --label-b "Away from camera"
.\.venv\Scripts\python.exe -m traffic_orchestra rerun <job_id>    # reuses detections
```

## Architecture

```
frontend/ (Next.js 16, static export)  ->  FastAPI (backend/traffic_orchestra/api.py)  ->  SQLite job store
                                                       | spawns + supervises
                                                       v
                                       worker process (one job at a time, model loaded once)
     media.py     ffprobe/ffmpeg (argument lists, no shell): validate, normalise, stream frames, encode
     detector.py  RF-DETR Nano  ->  tracking.py  ByteTrackTracker (one per job)
     motion.py    global camera motion (LK flow + RANSAC similarity), cached per detection
     analytics.py crossings / stationary / heatmap / class vote     (pure, unit-tested)
     render.py    annotated + comparison videos from saved analytics (no detector)
     pipeline.py  stages, detection cache, exports, manifest
```

- Paths are server-generated. Uploads are streamed to disk with a size cap. Downloads come from a fixed allowlist.
- On start-up, a job interrupted by a restart is marked **interrupted**. A hard kill leaves partial files that the
  next run deletes.

## Development

```powershell
# backend tests: unit + API + pipeline (needs FFmpeg; no model download, no network)
.\.venv\Scripts\python.exe -m pytest
# frontend
cd frontend; npm test; npm run lint; npm run typecheck
# live UI development: API on :8000, Next dev server on :3000 proxying /api
.\.venv\Scripts\python.exe -m traffic_orchestra serve
cd frontend; npm run dev
```

The test fixtures in `backend/tests/fixtures.py` and the stub detector in `test_pipeline.py` are **synthetic**. They test
measurement logic and plumbing, not the model. Real-footage checks are described in RESEARCH.md §9.

Scripts: `scripts/spike.py` and `bench_detector.py` (benchmarks), `slit_scan.py`, `validation_tiles.py` and
`stationary_review.py` (manual validation aids, using camera-stabilised crops), `reliability_check.py` (live cancel/restart checks).

## Notes

- **Synced folders.** If the project sits in OneDrive, Dropbox or similar, `.venv` (~1.5 GB), `node_modules`, `models` and
  `data` will sync unless you exclude them. Set `TO_DATA_DIR` and `TO_MODELS_DIR` to an unsynced location if needed.
- With little free RAM, processing slows down. Close other applications, or lower the working resolution.

## Licences

Traffic Orchestra's code is Apache-2.0. RF-DETR Nano weights are Apache-2.0. See
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) for all components, and [samples/SOURCES.md](samples/SOURCES.md)
for the footage.
