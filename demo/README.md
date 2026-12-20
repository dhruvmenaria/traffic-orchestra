# Demo — E18 Lysaker (public-domain footage)

Everything here comes from `samples/e18_lysaker_02.mp4`:
[File:E18-Lysaker (02).ogv](https://commons.wikimedia.org/wiki/File:E18-Lysaker_(02).ogv) by Kjetil_r,
Wikimedia Commons. The licence is **public domain** (`{{PD-self}}`, own work, 2010-04-23), so publishing annotated
derivatives is allowed and no attribution is required. We credit the author anyway.

No other footage is used in the demo. In particular, nothing from the CC BY-NC-ND Madison intersection clip appears here,
because its licence forbids sharing derivatives.

## Portfolio clip

`demo/traffic_orchestra_demo.mp4` is 1920×1080 H.264 (yuv420p, fast-start), 29.6 s, with no audio. It is
**not committed**, because `*.mp4` is gitignored. To rebuild it, first process the clip (see "Sample footage" in the
main README); the committed CSV and JSON outputs alone are not enough, because the script needs `comparison.mp4`. Then run:

```powershell
.\.venv\Scripts\python.exe scripts\make_demo.py data\jobs\<job_id> --out demo\traffic_orchestra_demo.mp4
```

(The original was built from this folder, `demo\e18_lysaker_02`, which also held the two MP4s at the time.)

- **0–24.4 s:** an unedited excerpt of `comparison.mp4`, played in real time. The counters and the crossing score change
  at the moment each crossing is confirmed. The amber notes state that the camera drifts and that the counting line
  is fixed to the image.
- **24.4–29.6 s:** the end card [`traffic_orchestra_demo_endcard.png`](traffic_orchestra_demo_endcard.png), which
  states the test scope:
  - this is the development clip, so its match with the manual count is a regression check;
  - held-out results: no false positives found, 4 misses;
  - no accuracy score;
  - the camera-motion limitation;
  - hardware.
- The script refuses to build if the job is not this clip, or if its counts differ from the manual reference
  (25/19), because the end card says they match. It identifies the clip by the SHA-256 of the transcode used here
  (`run_manifest.json`). A transcode made with a different FFmpeg build may hash differently. If so, update
  `EXPECTED_SHA256` in the script; the count check still applies. It checks the frame count, codec and duration, and decodes the
  whole file.

## Outputs of the run (`e18_lysaker_02/`)

These come from a fresh clone, set up and run with the documented commands on a **CPU** (Intel i5-11400H, 3.52
frames/s for detection and tracking). They were re-rendered with the final renderer; the cached detections were
reused, and analytics are unchanged since the frozen commit `3366188`.
`python -m traffic_orchestra verify` passes all 19 checks.

| File | What it is |
|---|---|
| `comparison.mp4` | 1920×1080, 30.4 s. The original and annotated views side by side, with counters synchronised to playback and the crossing score (not committed) |
| `annotated.mp4` | 1280×720 working resolution with overlays burned in (not committed) |
| `events.csv`, `summary.json` | 44 crossings (25 towards the camera, 19 away) and 4 stationary **episodes**: a parked car (24.8 s), two episodes of one crawling truck, and one crawling car. These are episodes, not unique stopped vehicles |
| `candidates.csv` | 46 side changes: 44 counted, and 2 rejected (a car at 5.8 s and a bus at 16.8 s on the service road crossed the line's extension, not the segment) |
| `heatmap.png` | Cumulative image-space occupancy |
| `run_manifest.json` | Source hash, versions, settings and timings |
| `preview.jpg` | Frame at 24.6 s of `comparison.mp4`, used in the main README |

The line runs from normalised (0.53, 0.49) to (0.64, 0.99), across both carriageways. It ends at the wall
on the far side of the road, so the adjacent service road is excluded.

**What the manual check means.** A blind slit-scan count of this clip gives 25 towards the camera and 19 away,
matching the app. The rules and settings were developed on this clip, so this is a **regression check, not
independent validation**. Results on unseen footage are in `research/heldout/RESULTS.md`, and no accuracy score is
claimed.

The camera drifts up to 84 px over the clip (about 56 px right and 60 px up). Camera motion is estimated and removed
for stationary episodes only. Crossings use the image-fixed line (RESEARCH.md §9b).

Audio is omitted from all exports.
