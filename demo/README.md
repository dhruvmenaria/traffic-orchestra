# Demo outputs — E18 Lysaker (public-domain footage)

These are real outputs of Traffic Orchestra for `samples/e18_lysaker_02.mp4`
([Wikimedia Commons](https://commons.wikimedia.org/wiki/File:E18-Lysaker_(02).ogv), public domain).
The run used CPU only: an Intel i5-11400H with RF-DETR Nano at 384 px.

| File | What it is |
|---|---|
| `comparison.mp4` | 1920×1080, 30.4 s. The original and annotated views side by side, with counters synchronised to playback and the crossing "score" |
| `annotated.mp4` | 1280×720 working resolution with overlays burned in |
| `events.csv`, `summary.json` | 44 crossings (25 towards the camera, 19 away) and 4 stationary episodes: a parked car (24.8 s), plus two episodes of a truck and one of a car crawling in the queue (near-stationary by definition) |
| `heatmap.png` | Cumulative image-space occupancy |
| `run_manifest.json` | Source hash, versions, settings and timings |

The line runs from normalised (0.53, 0.49) to (0.64, 0.99), across both carriageways. It ends at the wall
on the far side of the road, so the adjacent service road is excluded.

**Manual check:** the counts in this demo match a manual slit-scan count of the same clip: 25 towards
the camera and 19 away. See RESEARCH.md § "Real-video validation" for the method, the errors found and
the caveats. That was one 30-second clip with one annotator. It does not establish an accuracy figure.

The camera drifts about 80 px over the clip (56 px right, 60 px up). Camera motion is estimated and removed for the stationary estimate, and the summary carries a camera-motion notice. See RESEARCH.md §9b.

Audio is omitted from all exports.
