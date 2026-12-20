# Traffic Orchestra

Traffic Orchestra turns a short traffic clip from a fixed camera into a measured, annotated analysis.
It detects vehicles with **RF-DETR Nano** and tracks them with **ByteTrack**. It then counts crossings of a line you
draw, in each direction and by class, and finds stationary episodes and where image space is occupied.
The results are exported as side-by-side and annotated MP4s, CSV files, JSON and a heatmap.

Everything runs on your computer. No cloud service, paid API or LLM is involved, and no account or credentials are
needed. The only network access is a one-time model download.

> **Portfolio prototype.** This is a personal computer-vision project, not a validated traffic-safety, enforcement or
> monitoring system. Its counts have been checked on a handful of short clips by one person (see
> [How it was evaluated](#how-it-was-evaluated)). Do not use them for decisions about safety, enforcement or
> infrastructure.

![Comparison export: original and annotated views with live counters and the crossing score](demo/e18_lysaker_02/preview.jpg)

*Frame from the comparison export, using public-domain footage: [E18-Lysaker (02)](https://commons.wikimedia.org/wiki/File:E18-Lysaker_(02).ogv) by Kjetil_r, Wikimedia Commons.*

The demo outputs for that clip are in [`demo/`](demo/README.md). The 29.6 s portfolio video (`demo/traffic_orchestra_demo.mp4`)
is not in the repository. `scripts/make_demo.py` builds it.

## Technology

| Part | What is used |
|---|---|
| Detection | [RF-DETR](https://github.com/roboflow/rf-detr) 1.13.2, **Nano** model with COCO weights (Apache-2.0), input 384 px |
| Tracking | [`trackers`](https://github.com/roboflow/trackers) 2.7.1 `ByteTrackTracker`; `supervision` 0.34 for detection containers |
| Inference runtime | PyTorch 2.16.0 (CPU wheels, locked); optional CUDA wheels (tested: 2.14.1+cu130) |
| Video | FFmpeg / ffprobe, an external program called with argument lists and no shell; OpenCV 5.1 for image processing and optical flow |
| Backend | Python 3.12, FastAPI + uvicorn, SQLite (WAL), a separate supervised worker process |
| Frontend | Next.js 16.5 static export, React 19, TypeScript, Tailwind CSS 4 |
| Measurement logic | Our own code (`backend/traffic_orchestra/analytics.py`, `motion.py`): finite-segment line crossing with hysteresis, stationary episodes, camera-motion estimation and occupancy heatmap |

Dependencies are pinned in `uv.lock` / `requirements.txt` and `frontend/package-lock.json`.

## What it measures (and what it doesn't)

| Measure | Definition |
|---|---|
| **Line crossings** | A tracked box's anchor (bottom-centre) moves from one side of the **finite** segment you drew to the other. The first side a track is seen on is never counted. A deadband (0.6% of the frame diagonal) and a 0.1 s confirmation suppress jitter. A later crossing in the opposite direction is a new event. Two tracker artefacts are removed, only with positive evidence: a box that **jumps** across the line and straight back within 1 s (both crossings at box-jump speed), and a second track crossing the same way within 0.25 s **whose box overlaps the first in the same frame** (IoU ≥ 0.7, i.e. two boxes on one vehicle). Close followers, side-by-side vehicles, motorcycles beside cars and smooth reversals all count. Every side change is listed in `candidates.csv` with the reason it was or was not counted. |
| **Scope** | The region of interest (optional) minus any **exclusion zones** you draw. One rule applies everywhere: a track is in scope in a frame when its **anchor (bottom-centre of the box)** is inside the region and outside every zone. Out-of-scope tracks are not drawn (no box, label or trail) and add nothing to tracks in view, stationary episodes, the heatmap or the track/class totals. A crossing counts only if its **interpolated crossing point** on the line is in scope. |
| **Direction A / B** | A is the cyan arrow drawn in the editor, B the violet one. You can rename both. |
| **Tracks in view** | Tracks with a confirmed ID in the current frame (inside the region, if one is set). **These are not unique real-world vehicles.** |
| **Stationary episodes** | A stretch of time during which one track ID is stationary: the smoothed anchor moves ≤ 0.08 box-heights per 1 s window; an episode ends only above 2× that. Time accumulates in video time and stops while the track is missing. It under-estimates stopped time by up to one window. Camera drift and shake are estimated from the background and removed first (switchable under *Advanced*). Boxes cut off by the frame edge are measured from their free edges. A stop of the same track that briefly passing traffic interrupted is joined back together. **Episodes are not unique stopped vehicles:** occlusion or an ID switch can fragment one vehicle's stop into several episodes under different IDs, and a vehicle that stops twice has two. On small, distant vehicles it **can't tell stopped from crawling** below about 0.1 box-heights/s. **It does not indicate engine idling or parking.** |
| **Heatmap** | Cumulative **image-space occupancy**: vehicle-seconds of anchors per cell, smoothed and scaled to the 99th percentile. **It is not traffic density, speed or risk.** Perspective makes distant areas look denser. |

Not provided: speeds (no calibration), licence plates, faces, accident prediction or live monitoring.
The app analyses **uploaded videos**. On-screen it says "processing" and "playback", never "live".

**Known failure modes**
- Occlusion can split one vehicle into several track IDs, or swap IDs, so a crossing can be missed or double-counted.
- COCO classes are coarse: vans and cars with trailers often come out as "truck".
- Small, distant vehicles may be missed at the default detector size.
- The app assumes a fixed camera. It estimates camera motion and warns when it finds any: a notice for slow drift, and "treat everything as approximate" for panning or handheld footage. **Only stationary episodes are compensated.** The counting line, tracks in view and heatmap stay in image coordinates, so the line is fixed to the image, not the road. When motion is detected, this is stated in the live panel, the final summary, the footer of `comparison.mp4` and the counter panel of `annotated.mp4`.
- Camera-motion estimation needs static background texture. At night it can be unreliable (RESEARCH.md §9e).
- When placing the line, don't end it where vehicles queue and overlap, and keep it off adjacent roads you don't want to count.
- **Off-road false detections.** RF-DETR Nano sometimes labels static objects (a roadside sign) or people on a footpath
  as "car". These tracks can look exactly like real parked vehicles: on the tested clips their confidence overlapped
  that of a verified parked car, and a motion filter would drop parked cars too. So the app does not filter them
  automatically. **Draw exclusion zones** over signs, footpaths, roofs or parking you don't want measured.
- **Draw zones inside the kerb.** A zone that overlaps the road edge also removes real vehicles for the frames their
  anchor is inside it (crossings are unaffected unless the crossing point is inside the zone).
- **Box swelling can switch IDs.** A detector box that briefly grows over a car's shadow or road markings can make the
  tracker start a new ID for the same car.

## How it was evaluated

| Clips | Role | What it shows |
|---|---|---|
| E18 Lysaker (02), public domain | **Development / tuning.** Rules and settings were developed against it | Counts match a blind manual count (25/19). This is a **regression check, not validation** |
| Madison Ave intersection A/B, CC BY-NC-ND (private use only) | **Tuning** of the stationary and artefact rules | Every stationary episode reviewed by eye; artefact rules derived here |
| A4 Bautzen (day), Avtocesta (night), Wikimedia Commons, CC BY-SA 4.0 / CC BY 3.0 | **Held-out.** Code frozen at commit `3366188` before they were opened; manual counts made blind | A4: 1 TP, 1 missed (occlusion), 0 FP. Avtocesta: 9 TP, 3 missed (clip start, ID switch, glare), 0 FP, 1 ambiguous |

**No accuracy score is claimed.** The held-out sample is three short clips, one of them excluded because of a
line-placement error, with one annotator. Misses come mainly from track continuity (occlusion, ID switches, night
glare), not from the crossing rules.

**Reproducibility.** Two fresh clones, at `3366188` and the release commit `7d5715c`, were set up and run with the
commands below on the test machine. Both reproduced the E18 counts (25/19). The release clone's `events.csv` and
`candidates.csv` were byte-identical to `demo/e18_lysaker_02/`, and `verify` passed all 19 checks. See [RESEARCH.md](RESEARCH.md) §9–9f and
[`research/heldout/RESULTS.md`](research/heldout/RESULTS.md) for every event, the misses and the evidence images.

## Requirements

- **Software:**
  - [uv](https://docs.astral.sh/uv/getting-started/installation/), which installs Python 3.12 for you;
  - Node.js 20+ and npm, to build the web interface;
  - FFmpeg and ffprobe on `PATH`, with an H.264 encoder (libx264 preferred);
  - Git.
- **Hardware:** the test machine had a 6-core Intel i5-11400H CPU, 8 GB RAM and Windows 11. A GPU is optional.
  - On that CPU, detection and tracking ran at 3.5–5.9 frames/s. A 30 s, 720p clip took about 3–6 minutes end to end.
  - The minimum RAM was not measured. With little free memory, processing slows down.
- **Disk:**
  - the Python environment, about 1.2 GB (CPU wheels);
  - `frontend/node_modules`, a few hundred MB;
  - model weights, 349 MB;
  - job outputs, tens of MB per job. Uploads are refused when free space drops below 1 GB.
- **Network:** needed for setup and **the first processing run**, which downloads the RF-DETR Nano weights
  (349 MB, from `repo.roboflow.com`, MD5-checked by `rfdetr`) into `./models`. After that, the app works offline.

## Quick start — Windows (PowerShell)

```powershell
winget install Gyan.FFmpeg            # if FFmpeg is not installed yet (open a new terminal afterwards)
git clone https://github.com/dhruvmenaria/traffic-orchestra.git
cd traffic-orchestra
.\scripts\setup.ps1      # .venv with Python 3.12 + pinned CPU deps (uv.lock), builds the web UI
.\scripts\run.ps1        # http://127.0.0.1:8000
```

If PowerShell blocks scripts, run them with `powershell -ExecutionPolicy Bypass -File .\scripts\setup.ps1`.

## Quick start — Linux / macOS

```bash
sudo apt install ffmpeg git       # Debian/Ubuntu; on macOS: brew install ffmpeg
git clone https://github.com/dhruvmenaria/traffic-orchestra.git
cd traffic-orchestra
./scripts/setup.sh       # needs uv and Node 20+
./scripts/run.sh         # http://127.0.0.1:8000
```

**`setup.sh` and `run.sh` were not run during verification. Only Windows was tested.** They mirror the PowerShell
scripts. Please open an issue if they fail.

**Without uv** (also untested): create a Python 3.12 virtual environment, then:

```bash
pip install -r requirements.txt
pip install -e . --no-deps
cd frontend && npm ci && npm run build
```

## Sample footage (not included)

The repository contains **no video files**. To reproduce the demo, download the public-domain clip from its source
and convert it to MP4. The app accepts MP4 and MOV.

```bash
curl -L -o e18_lysaker_02.ogv "https://commons.wikimedia.org/wiki/Special:FilePath/E18-Lysaker_(02).ogv"
ffmpeg -i e18_lysaker_02.ogv -c:v libx264 -crf 18 -pix_fmt yuv420p -c:a aac -movflags +faststart samples/e18_lysaker_02.mp4
```

[samples/SOURCES.md](samples/SOURCES.md) lists every clip used during development: its source, author and licence.
Check a clip's licence before publishing annotated output of it.

## Optional GPU (NVIDIA)

The CPU build is the default. To use CUDA wheels in the same environment:

```powershell
.\scripts\enable-gpu.ps1                 # installs torch/torchvision from the cu130 index
$env:TO_DEVICE = "cuda"; .\scripts\run.ps1
```

On Linux, run `uv pip install --python .venv/bin/python --reinstall torch torchvision --index-url https://download.pytorch.org/whl/cu130`.
Don't run `uv sync` afterwards, because it restores the locked CPU wheels. That is also how to go back to CPU:
`uv sync --frozen`.

**Tested configurations.**
- CPU: the locked torch 2.16.0+cpu on an Intel i5-11400H (Windows 11). Tested end-to-end from a fresh clone with the
  commands above, at 3.5–5.9 frames/s for detection and tracking.
- GPU: an NVIDIA GeForce RTX 2050 laptop GPU (4 GB), driver 592 / CUDA 13.1, torch 2.14.1+cu130, set up with
  `enable-gpu.ps1`. It ran at 25–29 frames/s.
- Not tested: any other GPU, `setup.sh`/`run.sh`, and Linux/macOS in general.

## Using it

1. **Upload** an MP4 or MOV (≤ 60 s, ≤ 500 MB). The app checks that it is real media, then shows its duration,
   resolution, frame rate (flagging variable rates), codec and any rotation.
2. **Draw the counting line** on one of five representative frames. Click twice, or drag. Drag the handles to adjust,
   or focus a handle and nudge it with the arrow keys. **Name both directions** and use *Swap directions* if needed.
   Keep the line on the road you want to count: an endpoint that reaches an adjacent road will count that road too.
3. Optionally **draw a region** (what to analyse) and **exclusion zones** (areas to ignore inside it): click the corners,
   then click the first corner to close. You can draw several zones. Changing either and pressing *Re-run analysis*
   re-measures everything from the cached detections and regenerates every export.

   **Line placement at roundabouts:** draw a short line across **one entry/exit arm**, end it on the footpath or at the
   frame edge, and name the directions after what they mean (for example "Entering roundabout" and "Leaving
   roundabout"). A long line through the middle crosses the ring twice, so one vehicle can produce two crossing
   events.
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
8. **Download** `comparison.mp4`, `annotated.mp4`, `events.csv`, `candidates.csv`, `summary.json`, `heatmap.png` and
   `run_manifest.json`.
   *Jobs → Delete* removes all of a job's files.

### Outputs

| File | Contents |
|---|---|
| `comparison.mp4` | 1920×1080 H.264 (yuv420p, fast-start). Original and annotated views, with counters that update as crossings happen, never final totals early. |
| `annotated.mp4` | The working resolution with overlays and a small counter display |
| `events.csv` | One row per counted crossing and per stationary episode. `time_s` is the interpolated crossing time; `counted_at_s` (= frame / fps) is when the count was confirmed, typically 0.05–0.25 s later. Episodes have `end_time_s` and `duration_s` |
| `candidates.csv` | Every side change of every track: `counted`, `suppressed` (box-jump pair, duplicate track) or `rejected` (line extension, outside the region), with the reason, related track and entry rate |
| `summary.json` | Totals by direction and class (crossing **events**, not unique vehicles), events, stationary episodes, candidate totals, the region and exclusion zones used, track statistics for tracks that were ever in scope (plus `tracks_never_in_scope`), camera motion, diagnostics, the definitions above, limitations |
| `heatmap.png` | Cumulative occupancy over a representative frame, with a legend |
| `run_manifest.json` | Source SHA-256, input metadata, model, checkpoint MD5, dependency versions, settings, resolutions, timings, source/working/processing frame rates, verification of both videos |

**Audio is omitted** from all exports, and in-app playback is muted. Exports play at real time (1×).
"Processing frames/s" means analysis speed, which is unrelated to playback.

## Configuration (environment variables)

All settings are optional environment variables. [`config.example.env`](config.example.env) lists them with their
defaults. The app needs no credentials.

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
# after downloading the sample clip (see "Sample footage")
.\.venv\Scripts\python.exe -m traffic_orchestra process samples\e18_lysaker_02.mp4 --line 0.53,0.49,0.64,0.99 --label-a "Towards camera" --label-b "Away from camera"
#   optional: --region x1,y1,x2,y2,...   --exclude x1,y1,x2,y2,x3,y3 (repeat per zone); all normalised 0-1
.\.venv\Scripts\python.exe -m traffic_orchestra rerun <job_id>    # reuses detections
.\.venv\Scripts\python.exe -m traffic_orchestra verify <job_id>   # re-checks durations, timestamps, CSV/JSON totals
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
`stationary_review.py` (manual validation aids, using camera-stabilised crops), `reliability_check.py` (live cancel/restart checks),
`make_demo.py` (the portfolio clip with its test-scope end card).

## Notes

- **Synced folders.** If the project sits in OneDrive, Dropbox or similar, `.venv` (~1.2 GB), `node_modules`, `models` and
  `data` will sync unless you exclude them. Set `TO_DATA_DIR` and `TO_MODELS_DIR` to an unsynced location if needed.
- With little free RAM, processing slows down. Close other applications, or lower the working resolution.

## Licence and attribution

The **original Traffic Orchestra code** in this repository is licensed under the [Apache License 2.0](LICENSE),
Copyright 2026 Dhruv Menaria.

That licence covers only the project's own code and documentation. **Third-party components are not owned by this
project and keep their own licences:**
- the RF-DETR model code and Nano weights (Apache-2.0, Roboflow), which are downloaded at run time and not
  redistributed here;
- `trackers`, `supervision`, PyTorch, OpenCV, FastAPI, Next.js and the other dependencies;
- the bundled Inter font (SIL OFL 1.1, licence file included);
- FFmpeg, an external program that is not distributed.

See [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

**Footage and images.**
- The demo images come from a public-domain Wikimedia Commons clip by Kjetil_r.
- The held-out evidence images in `research/heldout/evidence/` derive from CC BY 3.0 and CC BY-SA 3.0/4.0 clips. They
  keep those licences and their attribution, listed in [samples/SOURCES.md](samples/SOURCES.md).
- No footage is redistributed.
