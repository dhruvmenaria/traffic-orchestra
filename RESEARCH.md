# Research notes — Traffic Orchestra

The sources below were accessed on **2026-12-17**. Every number in this document was measured on the
development machine unless it is marked as a vendor or published figure.

## 1. Environment

| | |
|---|---|
| OS | Windows 11 Home 10.0.26300 |
| CPU | Intel Core i5-11400H (6 cores / 12 threads) |
| RAM | 7.7 GB total, with **~0.7 GB free** during development (heavy memory pressure) |
| GPU | NVIDIA GeForce RTX 2050, 4 GB, driver 592.00, CUDA 13.1 |
| Python | 3.12.13 (isolated `.venv` created by uv 0.11.21; the system Python is 3.13) |
| Node | 26.12.1, npm 11.20.0 |
| FFmpeg | 9.0.2 (gyan.dev full build). Has libx264, h264_nvenc, h264_mf and aac |
| Browsers | Chrome, Edge. Browser tests drove Chrome through playwright-core 1.66.0 |

## 2. Sources consulted

- RF-DETR: <https://github.com/roboflow/rf-detr> (README, LICENSE, `src/rfdetr/assets/coco_classes.py`),
  <https://rfdetr.roboflow.com/latest/> (install, pretrained, run/detection, API reference) and
  <https://github.com/roboflow/rf-detr_plus/blob/main/LICENSE> (PML-1.0)
- Trackers: <https://github.com/roboflow/trackers>, <https://trackers.roboflow.com/latest/trackers/bytetrack/>,
  <https://trackers.roboflow.com/latest/api/trackers/>
- Supervision: <https://supervision.roboflow.com/latest/deprecated/>,
  <https://supervision.roboflow.com/latest/detection/tools/line_zone/>,
  <https://supervision.roboflow.com/latest/detection/annotators/>
- ByteTrack (original): <https://github.com/FoundationVision/ByteTrack>
- OpenCV: <https://github.com/opencv/opencv/blob/4.x/LICENSE>
- Ultralytics: <https://docs.ultralytics.com/modes/track/>, <https://www.ultralytics.com/license>
- FFmpeg: the local build's `ffmpeg -encoders` output. The FFmpeg docs were used for filter and option syntax.
- PyPI JSON metadata for rfdetr, trackers, supervision, torch, opencv-python(-headless), fastapi and ultralytics
- Next.js 16 docs shipped in `frontend/node_modules/next/dist/docs/` (static exports, rewrites, cacheComponents, SPA guide)
- **Installed source code** (the authority where it disagreed with the docs): `rfdetr/detr.py`, `rfdetr/config.py`,
  `rfdetr/assets/model_weights.py`, `rfdetr/models/postprocess.py`, `trackers/core/bytetrack/tracker.py`,
  `trackers/core/base.py`, `starlette/responses.py`

## 3. Selected versions

| Component | Version | Why |
|---|---|---|
| Python | 3.12 | numpy 2.5.5 needs ≥3.12. 3.12 is the newest version every dependency supports, including the rfdetr extras |
| rfdetr | 1.13.2 | Latest (released 2026-12-12). The Nano detector weights are Apache-2.0 |
| trackers | 2.7.1 | Latest. Maintained ByteTrack with timestamp-aware Kalman steps |
| supervision | 0.34.0 | Latest. Used for the `Detections` container only |
| torch / torchvision | 2.16.0+cpu / 0.29.2+cpu | CPU default from the PyTorch CPU index. GPU tested with 2.14.1+cu130 / 0.29.1+cu130 (the newest the cu130 index served) |
| opencv-python | 5.1.0.95 | `trackers` requires `opencv-python`. **Do not also install `opencv-python-headless`** (needed by `rfdetr[stream]`): both ship `cv2` and overwrite each other |
| FastAPI / Starlette / Uvicorn | 0.168.1 / 1.10.0 / 0.58.0 | Starlette `FileResponse` serves HTTP Range requests natively, so video seeking works |
| Next.js / React / Tailwind | 16.5.3 / 19.3.1 / 4.3 | Static export served by FastAPI |

The exact Python dependency set is pinned in `uv.lock` and exported to `requirements.txt`.

## 4. Verified facts (from installed source)

**RF-DETR 1.13.2**
- Detector classes: `RFDETRNano` (384 px), `RFDETRSmall` (512), `RFDETRMedium` (576), `RFDETRLarge` (704,
  `rf-detr-large-2026.pth`), plus PML-licensed Atto, Femto, Pico, XLarge and 2XLarge (via `rfdetr[plus]`). `RFDETRBase`
  is deprecated (removal planned for 2.0).
- Checkpoint: `rf-detr-nano.pth`, downloaded from `https://repo.roboflow.com/rfdetr/nano_coco/checkpoint_best_regular.pth`
  (349 MB) with **MD5 validation**. The cache directory is `$RF_HOME`, then `$ROBOFLOW_HOME`, then
  `$XDG_CACHE_HOME/roboflow/models`, then `~/.cache/roboflow/models`. The app sets `RF_HOME=./models`.
- `predict(images, threshold=0.5, shape=None, ...)` expects **RGB** numpy or PIL input. It **stretch-resizes** to
  `shape` (`F.resize`, no letterbox), and `PostProcess` multiplies normalised boxes by the original width and
  height. So the returned `xyxy` values are pixels of the input frame. `threshold` keeps scores that *exceed* the value.
- Pretrained COCO checkpoints return **COCO-91 category ids**: bicycle 2, car 3, motorcycle 4, bus 6, truck 8.
- `model.inference(compile=True)` uses `torch.jit.trace` on CPU. **With torch 2.16 this raises
  `AttributeError: module 'torch.jit' has no attribute 'trace'`**. `inference(compile=False)` works but measured no
  faster than eager (166.5 vs 168.4 ms). The app uses eager `predict`, which also allows a per-job input size.

**trackers 2.7.1 — `ByteTrackTracker`**
- `update(detections, frame=None, timestamp=None)` returns `sv.Detections` **in a possibly different order**.
  Unmatched low-confidence boxes and tracks younger than `minimum_consecutive_frames` get `tracker_id = -1`.
- `lost_track_buffer` is in 30-FPS units: `max_frames_without_update = ceil(frame_rate/30 * lost_track_buffer)`.
- Passing `timestamp` (video seconds) makes the Kalman prediction use real elapsed time.
- Parameter names differ from older Supervision tutorials. `minimum_iou_threshold` replaces `minimum_matching_threshold`,
  and there is a single `high_conf_det_threshold`.

**Supervision 0.34.0**
- `sv.ByteTrack` was **removed in 0.31.0**. The deprecation page points to `trackers.ByteTrackTracker` and its
  `update()` method (verified).
- `sv.LineZone` (start, end, triggering_anchors, minimum_crossing_threshold, max_absent_frames) needs `tracker_id`
  and limits crossings to the band between perpendiculars through the endpoints. It has no spatial deadband,
  and the first observed side is taken without confirmation. The app implements its own crossing logic
  (§7) so it can test the finite-segment rule, add a deadband, use time-based confirmation, store event timestamps
  and classes, and handle regions. Each of these is covered by a unit test.

## 5. Licences (code and weights)

| Item | Licence | Use |
|---|---|---|
| rfdetr package | Apache-2.0 | ✔ |
| RF-DETR **Nano**/Small/Medium/Large detection weights | Apache-2.0 (rf-detr README) | ✔ Nano only |
| RF-DETR Atto/Femto/Pico/XLarge/2XLarge | **Roboflow PML-1.0**: needs a platform plan; commercial self-hosting needs Enterprise | ✘ avoided |
| trackers | Apache-2.0 | ✔ |
| supervision | MIT | ✔ |
| OpenCV | Apache-2.0 | ✔ |
| Original ByteTrack | MIT | reference only |
| Ultralytics package and YOLO weights | **AGPL-3.0**, or an Enterprise licence for closed-source use | ✘ not used |
| FFmpeg | LGPL/GPL (this build is GPL, with libx264) | invoked as an external program, not distributed |

## 6. Option A vs Option B

| | A: RF-DETR Nano + trackers + Supervision | B: small Ultralytics YOLO + `model.track()` |
|---|---|---|
| Licence | Apache-2.0 code and weights (Nano) | AGPL-3.0, or a paid Enterprise licence for closed-source products |
| Tracking | Separate maintained ByteTrack, explicit per-frame calls, timestamp-aware | Built in (BoT-SORT, ByteTrack, OC-SORT and others); one call |
| Control over time / IDs | Full: we pass video timestamps and own the tracker per job | Abstracted; per-frame loops need `persist=True` and fps callbacks |
| Install footprint | rfdetr + torch (CPU wheels) | ultralytics + torch |
| Spike result | Works end to end (below) | Not installed |

**Decision: A.** It is the permissively licensed default, and the spike met the requirements. B was evaluated on
documentation and licence terms only. I did not install or benchmark it, so I make no speed or accuracy claims about it.

## 7. Integration spike and benchmarks (real footage: `samples/e18_lysaker_02.mp4`)

The spike (`scripts/spike.py`) loaded RF-DETR Nano, detected vehicles on 60 frames, ran ByteTrack, rendered a
labelled frame and encoded an MP4 through an FFmpeg pipe. The MP4 was H.264 yuv420p with exactly 60 frames and
a 2.000 s duration. The reports are in `research/benchmarks/`.

**Detector microbenchmark** (`scripts/bench_detector.py`, 20 frames sampled across the clip, after warm-up):

| Device | Input | Median ms/frame | ≈ frames/s | Vehicle detections/frame (score ≥ 0.3 / ≥ 0.5) |
|---|---|---|---|---|
| CPU (6 threads) | 384 | 168.4 | 5.9 | 26.3 / 14.8 |
| CPU | 512 | 308.8 | 3.2 | 29.6 / 17.4 |
| CPU | 576 | 424.5 | 2.4 | 30.1 / 17.2 |
| CPU | 704 | 657.6 | 1.5 | 30.7 / 17.9 |
| RTX 2050 (torch 2.14.1+cu130) | 384 | 24.0 | 41.6 | 26.3 / 14.8 |
| RTX 2050 | 512 | 38.5 | 26.0 | 29.5 / 17.4 |
| RTX 2050 | 576 | 45.5 | 22.0 | 30.2 / 17.3 |

These are counts of raw detections, not accuracy. Going from 384 to 512 adds about 13% more detections, mostly
small distant vehicles, at almost twice the CPU cost. **The default is 384**, and 512 and 576 are offered in the UI.

**Full pipeline, 30.4 s clip (912 frames, 1280×720 working copy)**

| Run | Detect + track | Processing rate | Render (2 videos) | Total |
|---|---|---|---|---|
| CPU, CLI, first run (includes the 349 MB weight download in an earlier step) | 254 s | 3.76 frames/s | 100 s (before optimisation) | 365 s |
| CPU, through the web app | — | 3.33 frames/s | — | 336 s |
| CPU, re-analysis with cached detections (line edited in the UI) | reused | — | 99 s | 108 s |
| CPU, re-render after the renderer optimisation (CLI) | reused | — | 50 s | 55 s |
| GPU RTX 2050 (scratch env), CLI | 59 s (includes CUDA model load) | 25.0 frames/s | 46 s | 113 s |

- The CPU pipeline rate (3.3–3.8 frames/s) is below the detector microbenchmark (5.9). Frame decoding, tracking
  and I/O share the CPU, and the machine was memory-constrained.
- **The CPU and GPU runs gave identical results** (44 crossings, 74 track IDs). So did two separate CPU runs.
- Profiling (`cProfile`) cut rendering from 88 to 28 ms per frame. Most of the saving came from caching glyph masks and
  rounded-rectangle masks, and from blending only small regions.
- Memory: the worker's working set peaked at about **390 MB** during a full job (psutil). Process RSS was 773 MB right
  after the model loaded in the spike. Windows trims working sets under memory pressure, so the private footprint may
  be higher than the working-set figure.
- Model load from the cache took 3.3 s on CPU. The first run also downloads the 349 MB checkpoint (about 45 s on this connection).

**Tracker tuning.** RF-DETR scores are lower than ByteTrack's defaults assume. On this clip the median vehicle score
was 0.55 (interquartile range 0.41–0.74). With the default `track_activation_threshold=0.7` and
`high_conf_det_threshold=0.6`, only 566 of 1105 detections in the spike received IDs. The app passes detections
≥ 0.30 to the tracker and uses 0.50 for both the activation and high-confidence thresholds. All tracker
parameters are recorded in every manifest.

## 8. Design decisions grounded in the findings

- **One coordinate space.** FFmpeg produces a working copy with rotation applied, constant frame rate
  (`fps` filter, `-fps_mode cfr`), even dimensions and square pixels. Frame *i* is at *t = i / fps*. Lines and regions
  are stored as fractions of that frame. The editor maps clicks through the letterbox (`object-fit: contain`). That
  mapping is implemented in TypeScript and Python and tested on both sides with the same worked example.
- **Detect once, analyse many times.** Only the tracked boxes (`tracks.jsonl`) depend on the detector. A cache key
  over the source hash, detector input size, working size, frame-rate cap, confidence, bicycle flag, tracker
  parameters and model decides when they can be reused. Editing the line, region or thresholds re-measures and
  re-renders in about 1–2 minutes on CPU, instead of about 6.
- **Finite-segment crossing with hysteresis.** These rules are custom, not `sv.LineZone`:
  - anchor at the bottom-centre of the box;
  - a deadband of 0.6% of the frame diagonal;
  - a new side must last 0.1 s of video time and at least 2 observations;
  - the path between the last old-side observation and the first new-side observation must intersect the segment;
  - the first observed side is never counted;
  - a later reverse crossing is a new event;
  - each event is keyed by (track, frame).
- **Edge snapping (added after real-video validation).** An endpoint drawn within 1.5% of a frame border is
  extended 12 px past that border. Boxes cut off by the frame have their anchor clamped to the border, so with the
  line drawn to y = 712.8 in a 720 px frame, three real crossings fell on the line's extension and were missed.
- **Stationary estimate in video time.** It compares smoothed early-window and late-window anchor averages, measured in
  box-heights per window, which normalises for perspective. A frame where motion can't yet be judged neither adds time
  nor ends an episode. Frames where the track is missing add nothing. Gaps longer than 0.5 s break continuity.
  Three changes were added after real-footage validation (§9b):
  - **Camera-motion compensation.** Anchors are mapped into the reference frame before motion is measured.
  - **Hysteresis.** A run starts at ≤ 0.08 box-heights per window and ends only above 2 × 0.08.
  - **Edge-clipped boxes.** For boxes within 1% of the border, motion is measured from the free edges, because a clipped
    box's centre does not follow the vehicle. A box clipped on both sides of an axis gives no verdict.
  - **Same-track merge.** A stop that resumes within 3 s, where the previous run ended, continues the earlier episode.
    This rejoins stops split by occlusion. Episodes from different tracks are never merged (§9c).
- **Camera-motion estimation (`motion.py`).** Corners are taken on a keyframe while masking tracked vehicle boxes. They
  are tracked with pyramidal Lucas-Kanade on 640 px grayscale frames, with a forward-backward check under 1 px, and
  points that land on vehicles are dropped. A RANSAC similarity transform (`estimateAffinePartial2D`, 1 px threshold)
  is fitted, the keyframe is refreshed on falling inliers or every 150 frames, and transforms are chained. The result
  is cached per detection key. A first attempt with chained phase correlation drifted about 20 px from ground truth
  over 30 s because the dense traffic biased the correlation, so it was rejected.
- **VFR detection.** The first version computed the coefficient of variation of packet timestamps read in decode
  order. That gave a false "VFR" for constant-rate H.264 with B-frames, because the last presentation times of the
  window aren't read yet. It now drops a 16-packet reorder margin and reports the share of intervals more than 20% off
  the median. A genuine VFR test file is detected, and normalisation turns it into exactly duration × fps frames.

## 9. Real-video validation

**Footage:** `samples/e18_lysaker_02.mp4`, public domain (see `samples/SOURCES.md`). It is 30.4 s of an elevated,
mostly fixed camera over a 6-lane motorway in daylight.

**Method.** For every frame, the pixels along the counting line were sampled and stacked over time into a
time-space image (`scripts/slit_scan.py`). Each crossing vehicle appears as a blob, and the median barrier
separates the two directions. I counted blobs on the **unmarked** images first
(`research/validation/slit_*_blind.png`). I then compared them with the model's events
(`*_with_model_events.png`) and checked every disagreement against full frames
(`research/validation/*.jpg`). The annotator was one person (the developer), with no second labeller.

**Line as first drawn** (endpoint A reached across the wall onto a service road; endpoint B stopped 7 px above the frame edge):

| Direction | Model events | Correct highway crossings | Crossings by service-road vehicles | Missed |
|---|---|---|---|---|
| Towards camera | 27 | 25 | 2 (white van at 5.8 s, bus at 16.8 s), both genuine crossings of the drawn segment | 0 found |
| Away from camera | 16 → **19 after edge snapping** | 16 → 19 | 0 | **3 before the fix** (motorcycle 0.9 s, car 9.4 s, car 25.6 s, all boxes cut off by the bottom edge); 0 after |

**Line moved to the highway side of the wall** (done in the UI; detections reused): **25 towards and 19 away**,
the same as the manual highway count.

**Other observed errors and limitations**
- **ID switches happen.** One SUV went #42 → #48 → #42 within a second under occlusion by a bus. It was still counted
  once, but the summary reports 44 tracks with gaps and 287 reappearances over 74 IDs. In heavier occlusion, a
  switch or fragmentation exactly at the line would miss or double-count a crossing (a unit test documents the
  missed case).
- **Class errors:** a car towing a trailer was labelled "truck". 38 of 74 tracks changed per-frame class at least once.
  The confidence-weighted vote picks one class per track, but class accuracy was not systematically measured.
- **Congestion:** in 14–18 s, the slit-scan blobs of bumper-to-bumper vehicles merged. Frame crops resolved them
  (two cars in adjacent lanes, and a bus), but confidence in "0 missed" is lower for that stretch.
- **Stationary estimate:** see §9b. The first version missed the parked car entirely. With camera-motion
  compensation, hysteresis and edge exclusion, it is detected for 19.8 s.
- **This is the development clip.** The crossing rules and tracker settings were developed and checked against it, so
  matching its manual count is a **regression check, not independent validation**. Two unseen clips were evaluated
  afterwards with frozen code (§9e), including one at night with glare. Rain, other camera heights and other
  countries' vehicle types were not tested for counting. **No accuracy percentage is claimed.**

## 9b. Camera motion and the stationary estimate (added 2026-12-18)

**Ground truth.** Two static building patches were template-matched (score 0.98–0.99) against frame 0 at eight times
across the E18 clip. The "fixed" camera drifts **+56 px horizontally and −60 px vertically over 30 s**, with a slight
zoom (scale 0.997–1.001).

| Clip | Camera | Estimated max motion | Residual vs template ground truth | Unreliable frames | Time |
|---|---|---|---|---|---|
| E18 Lysaker (public domain) | Fixed mount, slow drift | 84 px (5.7% of the diagonal) | **mean 0.9 px, max 1.7 px** (16 checks) | 0 / 912 | 6.5–9.6 s CPU |
| Berlin Zoo crossroads, 72–102 s (CC BY-SA 4.0, night) | **Handheld**, pans | 164 px (11%), scale 0.955–1.033 | mean 3.4 px, max 6.2 px (10 checks) | 0 / 899 | 6.4 s CPU |

On the handheld clip the similarity model cannot fully represent rotation-induced perspective change, so its error is
larger. Strong motion (more than 8% of the diagonal, or a scale change beyond 2%) therefore triggers a "treat
everything as approximate" warning. Moderate drift (more than 0.5%) triggers a notice.

**E18 stationary results, step by step:**

| Version | Episodes | Notes |
|---|---|---|
| Image-space only (original) | 0 | The parked car (#24, tracked for 28 s) was missed: camera drift made it "move" 0.02–0.22 box-heights/s |
| + camera-motion compensation | 3 | The parked car's anchor standard deviation dropped from 13 px to 1.6 px. Two fragments of 3.7 s and 5.7 s: jitter on its 32 px box still crossed 0.08 |
| + hysteresis (exit at 2× entry) | 5 | The parked car became **one episode, 8.3–28.2 s (19.8 s)**. A distant truck (#4) and a car (#10) were flagged |
| + frame-edge exclusion (superseded) | 4 | #24 19.8 s; #4 4.5 + 4.1 s; #10 3.7 s. Edge-clipped boxes were skipped, but this missed a parked car on the second clip (§9c) |
| **Final:** free-edge reference for clipped boxes + same-track merge | 4 | **#24 parked car 3.8–30.4 s (24.8 s, merged from 5 runs)**; #4 truck 6.3 + 12.9 s; #10 car 3.7 s |

The final result was checked visually on camera-stabilised crops (each frame warped into the reference frame):

- **#24:** truly parked, a true positive. It covers 24.8 s of about 27.6 s observable after the 1 s window.
  Passing-traffic occlusions had split it into 5 runs, which the same-track merge joins.
- **#4 and #10:** **not fully stopped.** Both crawl in the congested queue at about 0.05–0.07 box-heights/s (#4: about
  3.4 px/s on a 65 px box). That is below the definition's 0.08, so they are "near-stationary" by definition. #4 is
  partly cut off by the right edge, and its motion is measured from its free left edge.
- **Resolution limit (measured):** detector jitter on a small (32 px) parked car reaches about 0.13 box-heights per
  window after compensation. So the estimate **cannot distinguish stopped from crawling below about 0.1
  box-heights/s** for small, distant vehicles. Lowering the threshold would lose the parked car again. This is
  documented as a limitation rather than tuned away.
- A first version of the merge rule (resume within 3 s and within 0.5 box-heights of the stop's origin) turned a
  stop-and-go car (#5, creeping about 30 px over 8 s) into a 3.2 s "stop" built from 10 short pauses. The rule now also
  requires the vehicle to resume **where its previous run ended** (within 2 × 0.08 box-heights, using window-averaged
  positions). The false positive is gone and a regression test covers it.

## 9c. Second clip: fixed camera at a signalised intersection (added 2026-12-18)

**Footage:** "Madison Ave. & Kings Rd. Traffic Light Intersection EXT Shot" by Stephanie Huang,
<https://archive.org/details/madison-ave-kings-rd-intersection>.
- **Licence: CC BY-NC-ND 4.0.** It is used for private validation only. Annotated derivatives must not be
  published, so none of it appears in `demo/`.
- Found through the Internet Archive search API, after Wikimedia Commons search kept failing.
- Format: an iPhone HEVC MOV, 1920×1080, 138 s, tripod-mounted. Two segments were cut by stream copy (no re-encode) so
  the app ingests the original format:
  - **A, 0–59.5 s:** detected as **VFR** (5.3% of frame intervals irregular), normalised to a constant 29.349 fps.
  - **B, 78–137.5 s:** CFR at 29.645 fps.
- Camera motion: 0.5 px and 4.9 px max, so no warning (correct for a tripod).
- Processed on the GPU (scratch env): 28.0 and 29.1 frames/s for detect + track, 146 s and 144 s per 60 s segment in total.

**Stationary estimate: every episode reviewed** with `scripts/stationary_review.py` (stabilised crops at
start-1 s / start / middle / end / end+1 s of each episode):

| Segment | Episodes | Verdict |
|---|---|---|
| A | 19 | **All 19 are genuinely stopped vehicles**: queues at the red light, cars waiting in the underpass, cars waiting at the side-road stop lines, parked cars, a car parked at the right frame edge (39 s, one episode) |
| B | 10 | **All 10 are genuinely stopped vehicles**, including a car parked at the right frame edge (34.5 s) |

Failure modes observed (no accuracy rate is claimed):
- **Episodes are not vehicles.** One white car waiting at the side road for about 50 s appears as 4 episodes under
  4 track IDs (#7, #5, #65, #70): occlusion by passing traffic re-assigns the ID. Merging is deliberately same-track only.
- **Long occlusions still split a stop.** A dark SUV waiting at the stop line for 23 s became two episodes
  (36.1–43.2 s and 51.9–59.5 s), because passing cars hid it for longer than the 3 s merge gap.
- **Misses (spot check).** At 12 sampled moments I judged about 40 vehicle instances as stopped long enough to
  qualify, and about 32 were flagged. The misses came from:
  - **ID-switch warm-up:** a new ID needs window + threshold before it can be flagged.
  - **Unstable merged boxes:** over a cluster of parked cars at the frame edge.
  - **Overlapping cars at a stop line:** their boxes jitter, which splits runs that the strict merge rule does not
    bridge.
  - **Episodes ending early** as a queue starts to creep.

  Judgement calls are involved, so treat this as roughly 80%, not as a measured recall.
- **A rule I reverted:** skipping edge-clipped boxes (added for E18) **missed** the parked car at the right edge entirely
  on this clip, even though its anchor varied by only 0.5 px over 45 s. Motion is now measured from the box edges that
  are **not** on the border, with one reference chosen per evaluation window. A box clipped on both sides of an
  axis gives no verdict.

**Crossing counts:** a vertical line across the main road. It is validated with the slit-scan method, plus frame crops
wherever the slit could not resolve an event.

| Segment | Model events (final) | Visible crossings matched | Other events | Artefacts removed by the new rules |
|---|---|---|---|---|
| A | 11 (2 W, 9 E) | **8 / 8** | 3 at the line's far end: cars leaving the underpass, confirmed as real in frames | 1 **box-jump pair**: #3 "crossed" east then west 0.2 s apart as its box jumped to a neighbouring car and back |
| B | 10 (5 W, 5 E) | **9 / 9** | 1 at the far end (#47), **doubtful**: a queued car whose box changed shape at the line's end | 2 **duplicate tracks**: two IDs on one vehicle crossed within 14 ms (#39/#45 at 48.25 s, #62/#65 at 58.46 s) |

- The slit only covers the line itself, and endpoint A sits at the far edge of the road. So vehicles in the far lane
  touch the slit with their lowest pixels only, and misses there cannot be ruled out by this method.
- **New rules, added after these findings.** The first versions relied on timing and distance:
  - A track that crosses back within 1 s loses both events (box jump).
  - A second track crossing the same way within 0.25 s and the deadband distance (about 9 px) is not counted again
    (duplicate track).

  **An audit found both too aggressive, and they were replaced by evidence-based versions (§9d).** The final rules
  still remove all three artefacts above and leave E18 at 25/19.
- **Line-placement lesson:** do not end a counting line where vehicles queue and overlap. The doubtful #47 and the
  box-jump pair both happened at the line's far end, in front of the underpass exit.

**Optional GPU script, tested in the project environment.** `enable-gpu.ps1` first failed under Windows PowerShell 5.1:
`$ErrorActionPreference = "Stop"` turns uv's progress output on stderr into a terminating error when output is
captured. `setup.ps1` had the same pattern. Both now check `$LASTEXITCODE` instead. After the fix:
- The script installed torch 2.14.1+cu130 into `.venv`.
- An end-to-end job ran on `cuda` (RTX 2050) at 25.2 frames/s, and both exported videos decoded cleanly.
- It gave the same 35 crossings as the CPU run of that clip.
- `uv sync --frozen` restored torch 2.16.0+cpu.

## 9d. Audit of the crossing-artefact rules (added 2026-12-18)

The two §9c rules were reviewed for legitimate events they might suppress. Regression tests were written for four
cases (`backend/tests/test_analytics.py`). **The original timing-and-distance rules suppressed all four:**

| Case (test) | Geometry | Old rule | Why |
|---|---|---|---|
| Two vehicles following in one lane (`test_close_following_vehicles_in_the_same_lane_both_count`) | Same crossing point, 0.2 s apart | Second dropped as a duplicate | Same direction, < 0.25 s, 0 px apart |
| Small, distant cars in adjacent lanes (`test_far_adjacent_lane_vehicles_crossing_together_both_count`) | 8×6 px boxes, 6 px apart, same moment | One dropped as a duplicate | 6 px is inside the ~9 px deadband distance |
| Motorcycle filtering beside a car (`test_motorcycle_filtering_beside_a_car_both_count`) | 10×14 px beside 32×24 px, 7 px apart | One dropped as a duplicate | Same as above |
| A genuine reversal (`test_genuine_reversal_within_one_second_is_kept`) | Rolls over the line at 150 px/s and backs up 0.4 s later | Both dropped as a box jump | Timing alone |

Timing and proximity cannot separate these from the real artefacts, so both rules now **require positive evidence**:

- **Box-jump pair.** Same track, opposite directions, within 1 s, **and both crossings entered through a jump**. A jump
  means an entry rate of at least max(8 box-heights/s, 5 × the track's median rate over the previous second), or at
  least 15 box-heights/s with too little history. On Madison A the real pair (#3) entered at 32 and 20 box-heights/s.
  A smooth reversal is kept.
- **Duplicate track.** A different track, same direction, within 0.25 s, **and its box overlaps the counted track's box
  in the same frame with IoU ≥ 0.7** (boxes compared within 2 frames). On Madison B the real duplicates had IoU 0.91 and
  0.98, and the classes were car + truck on one vehicle. Following vehicles, adjacent lanes and a motorcycle beside a
  car do not overlap like that.

**Every side change is now recorded** in `candidates.csv` (and counted in `summary.json → crossing_candidates`) as
`counted`, `suppressed` or `rejected`, with the reason. For example: "duplicate of track 2: same direction 0.000 s
apart, boxes overlap IoU 1.00 in the same frame", or "crossed the line's extension, not the segment". Nothing is
silently dropped.

Re-running the tuning clips (regression checks, detections reused):

| Clip | Before audit | After audit | Suppressed |
|---|---|---|---|
| E18 Lysaker (02) | 25 / 19 | 25 / 19 | none (2 rejected: service-road vehicles on the line's extension) |
| Madison A | 11 (2 W, 9 E) | 11 (2 W, 9 E) | the #3 box-jump pair |
| Madison B | 10 (5 W, 5 E) | 10 (5 W, 5 E) | the #39/#45 and #62/#65 duplicates |

**Remaining risks** (documented, not tuned):

- Two genuinely separate vehicles whose boxes overlap with IoU ≥ 0.7 in one frame, both crossing in the same direction
  within 0.25 s, would be merged. An example is a car fully hidden behind a truck in a steep oblique view, if both
  are still detected. This is rare, and `candidates.csv` names every such case.
- A genuine reversal that also enters through a box jump would be dropped. A smooth jitter-free reversal is kept.
- Because the rule is now conservative, a box that swings back and forth over a line nearly parallel to traffic is
  **counted** (seen on the held-out Sendling clip, §9e). Keeping such events is preferred to suppressing real vehicles
  on timing alone.

## 9e. Held-out evaluation (added 2026-12-18)

The code was **frozen at commit `3366188`** before any held-out clip was opened. The protocol, the blind manual counts
and the per-event results are in [`research/heldout/`](research/heldout/): `PROTOCOL.md`, `MANUAL_COUNTS.md`,
`RESULTS.md` and `evidence/`. Thresholds were not changed after seeing the answers. Since the freeze, the only code changes are the
renderer's label placement, a player keyboard fix and the demo script. `analytics.py` and `pipeline.py` are unchanged.

- **Tuning/development clips:** E18 Lysaker (01, 02), Madison A/B and the Berlin excerpt. Results on them are
  regression checks.
- **Held-out clips** (Wikimedia Commons; chosen by licence and a source-only contact sheet; manual counts made from
  blind slit-scans before any model output was viewed):

| Clip | Licence | Manual (confident) | Model counted | TP | FP | Missed | Ambiguous |
|---|---|---|---|---|---|---|---|
| A4 Bautzen, distant autobahn, day | CC BY-SA 4.0 | 1 left, 1 right | 0 left, 1 right | 1 | 0 | 1 (occlusion + ID switch) | 0 |
| Avtocesta, motorway at night, towards | CC BY 3.0 | 12 (11 blind + 1 the annotator missed) | 10 | 9 | 0 | 3 (car on the line at clip start; ID switch at the line; track lost in glare) | 1 (pan onset) |
| Avtocesta, away | | 0 | 0 | 0 | 0 | 0 | 2 (tail lights near an endpoint) |
| Sendling Harras, urban, handheld | CC BY-SA 3.0 | **excluded**: the protocol's line was nearly parallel to traffic (placement error) | 6 | n/a | n/a | n/a | n/a |

What this shows, and what it does not:

- **No false positive was found** among the counted events that could be judged. **Misses come from track
  continuity** (occlusion, ID switches, glare), not from the crossing rules.
- A correctly suppressed duplicate on Avtocesta (IoU 1.00) shows the rule working on unseen footage.
- Camera-motion grading behaved correctly in daylight. **At night it is unreliable:** the scale estimate was 0.29, and
  only a median of 68 RANSAC inliers were found. Static texture is mostly absent at night.
- The sample is tiny, with one annotator, so **no accuracy score is given**.

## 9f. Release verification (2026-12-18)

**Fresh clone, documented commands only** (Windows 11, PowerShell 5.1; clone of `3366188` in a temporary folder):

- `.\scripts\setup.ps1` (uv-managed Python 3.12, locked CPU wheels: torch 2.16.0+cpu, `torch.cuda.is_available()` =
  False; npm ci; static build).
- `.\scripts\run.ps1`. The first job downloaded the RF-DETR Nano weights into the clone's `models\` (366,287,238 bytes,
  MD5-validated, downloaded once).
- In the browser: upload `e18_lysaker_02.mp4`, draw the documented line, then process on the **CPU** (i5-11400H) at
  3.52 frames/s, in 342 s.
  - Result: 25 / 19 crossings, 4 stationary episodes, 74 track IDs, identical to the development run.
  - Playback and seeking: the two videos stayed within 2.4 ms of each other, and slider seeking worked. The run also
    exposed a keyboard bug: with the slider focused, Shift+→ stepped 1 frame instead of 1 s. It was fixed after the
    freeze and checked in the browser (frame 601 → 631).
  - All 7 downloads returned 200 as attachments.
  - A second job, cancelled about 9 s into processing, ended as "Cancelled by user".
- `python -m traffic_orchestra verify <job>` passed all 19 checks:
  - each video's duration equals its frame count / fps;
  - every frame decodes;
  - H.264 yuv420p with faststart;
  - every crossing lies inside the clip;
  - each crossing is counted 0.05–0.23 s after it happens (at most 2 s is allowed);
  - `counted_at_s` = frame / fps;
  - events.csv, summary.json, the by-class sums and the final timeline value all agree per direction;
  - every excluded candidate has a reason.

**Second fresh clone, at the release commit `7d5715c`.** The `setup.ps1` exit code was 0, and the clone ran
torch 2.16.0+cpu. All 101 backend tests passed. The headless `process` command for the documented E18 line ran on
the CPU at 5.93 frames/s, against 3.52 in the browser run, where the browser and the server shared the machine. It
gave 25 / 19, and `verify` passed 19 of 19 checks. `events.csv` and `candidates.csv` are byte-identical to
`demo/e18_lysaker_02/`, and `make_demo.py` rebuilt the 888-frame demo from this clone's output. This clone used the
model cache from the first clone, so the weights were not downloaded again.

**GPU configurations actually tested:**
- NVIDIA GeForce RTX 2050 laptop GPU (4 GB), driver 592 (CUDA 13.1), torch 2.14.1+cu130 on Windows 11.
  - Through `enable-gpu.ps1` in the project `.venv`: one end-to-end job at 25.2 frames/s.
  - In a separate scratch environment: the Madison and held-out runs, at 27.5–29.1 frames/s (detection + tracking).
- No other GPU, driver, CUDA version or OS was tested.
- `setup.sh`/`run.sh` (Linux/macOS) were not run in this verification.

## 9g. Roundabout clip: off-road false detections and scope (added 2026-12-21)

A user clip (4K drone view of a roundabout, 17.3 s; licence not recorded, so it was used locally only and none of it is
committed) showed a roadside sign labelled "#23 car" (13.3 s) and an object on the footpath labelled "#24 car"
(16.7 s). Both created heatmap hotspots. Moving the line did not remove them.

**Confirmed causes (from the saved tracks):**
- **No region was set, and the re-run reused cached detections.** Changing the line re-measures but cannot remove a
  detection.
- **Detector false positives the tracker kept alive.** The sign track (#23) never moved (1 px over 2.8 s).
  Its median confidence was 0.46 (range 0.30–0.60). One detection above the 0.5 activation threshold started the
  track, and ByteTrack's low-confidence association kept it alive. The same sign had appeared earlier as #16.
  The footpath object (#24) was a 31×30 px box at a median of 0.41. Neither crossed the line, so counts were unaffected;
  overlays, tracks in view, the heatmap and the track and class totals were not.
- **A general detector-side filter was not adopted.** The share of detections ≥ 0.5 was 28% (#23) and 10% (#24). The
  verified **parked car on E18** scores 11% (median 0.41, 820 frames), and real night and distant vehicles on the
  held-out clips score in the same range. A confidence gate would delete them, and a motion gate would delete every
  parked car.
- **Two code faults in region handling:**
  - the exported and in-browser overlays still drew trails and grey boxes for out-of-region tracks;
  - the summary's track and class totals counted tracks that were never in the region.

  Both are fixed, with regression tests. They fail on the previous code and pass now.
- **The ID switch 25 → 27 at about 16.9 s was not a tracker bug in our code.** For frames 505–507 the detector's box
  swelled from about 70 px to about 131 px over the car's shadow and the give-way markings, and its confidence fell
  (0.68, then 0.51, then 0.30). A correctly sized box then started #27. No crossing was affected. Not fixed;
  documented as a limitation.

**Changes:**
- **Scope.** One scope rule applies to every measure and overlay: region minus exclusion zones, decided by the anchor.
  Crossings are decided by the crossing point.
- **Exclusion zones.** The single-polygon region could not have holes, and the off-road sources were scattered between
  the arms, so user-drawn exclusion zones were added. There can be up to 16 zones.
- **Wording.** Crossing totals are now labelled as **events**, and "tracks in view" no longer says "vehicles".
- **Roundabout guidance** in the editor and the README.

**Before and after (same detections, new job `d8d27bb359ee47e1`).** The line runs across the bottom-left arm, with A
"Leaving roundabout" and B "Entering roundabout". The zone covers the left verge, footpath and sign.

| | Line only | + 1 exclusion zone |
|---|---|---|
| Crossings (leaving / entering) | 3 / 9 | 3 / 9 |
| Track IDs in scope | 28 | 25 (3 never in scope: #16, #23, #24) |
| Peak tracks in view | 14 | 12 |
| Heatmap vehicle-seconds | 164.3 | 157.5 (−6.8 s, exactly the three tracks' time on screen) |
| `verify` | — | 21/21 |

No real track lost a frame.

**Manual check at this line.** I counted from the time-space image and frame crops **after** seeing the model's events,
so the count is not blind.
- Entering: 9, all matched. One car was already on the crosswalk at 0 s, and its anchor crossed at 0.15 s.
- Leaving: 3, all matched. One more car reached the line as the clip ended without completing the crossing, so it is
  ambiguous and was not counted.
- 0 false positives and 0 misses on one 17 s clip. This is not an accuracy figure.

**Regression and other clips:**
- **No region or zones, new code:** E18, A4, Avtocesta, Sendling and a second user clip (37 s, 4K intersection) all gave
  byte-identical `events.csv` and `candidates.csv`, and identical counts, tracks, episodes and heatmaps. E18 is still
  25/19, and `verify` passes 21/21 on each.
- **Zones on the second user clip,** drawn over two building roofs from the image alone:
  - First attempt: rectangles that overlapped the kerb at both corners. They cut frames from real turning cars.
  - Redrawn along the kerb: they removed two static rooftop false tracks and two rooftop "stationary episodes".
  - Crossing counts were unchanged at 20/29.
  - One real car still lost 54 of 701 frames where it drives along the kerb at the left frame edge.

## 10. Compatibility pitfalls found

1. `sv.ByteTrack` no longer exists (removed in supervision 0.31). Use `trackers.ByteTrackTracker.update()`.
2. `rfdetr` compiled CPU inference breaks with torch 2.16 (`torch.jit.trace` missing).
3. `opencv-python` (needed by trackers) conflicts with `opencv-python-headless` (needed by `rfdetr[stream]`).
4. numpy 2.5.5 dropped Python 3.11, so the project needs Python ≥ 3.12.
5. The cu130 PyTorch index served torch 2.14.1, not 2.16.0. GPU users get a different torch than the CPU lock.
6. Next.js 16 static export disallows rewrites, `cacheComponents` and `partialPrefetching`, which the scaffold
   enabled by default. The config is therefore phase-dependent: export for builds, and an `/api` proxy for `next dev`.
7. Next.js injects a route announcer with `role="alert"`. Browser tests must filter alerts by text.
8. `starlette.testclient` warns that httpx is deprecated in favour of `httpx2` (tests still pass).
