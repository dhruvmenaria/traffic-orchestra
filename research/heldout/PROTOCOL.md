# Held-out evaluation protocol (written before any model run on these clips)

- **Date:** 2026-12-18
- **Code frozen at commit `3366188`** ("Freeze Traffic Orchestra before held-out evaluation"). No threshold, rule or
  setting may change after seeing results on these clips. Any problem found is recorded, not tuned away.
- **Settings:** app defaults. Confidence 0.30, detector input 384, working long side 1280, frame-rate cap 30 fps,
  deadband 0.6% of the diagonal, confirmation 0.1 s, stationary 0.08 box-heights / 1 s window / 3 s threshold,
  camera-motion compensation on.
- **Tuning / development clips (NOT evidence of generalisation):** E18 Lysaker (01) and (02), Madison A and B, and the Berlin
  excerpt. Results on them are regression checks only.

## Held-out clips

None of these was opened or processed before this date. They were chosen from Wikimedia Commons by licence and from a
source-only contact sheet, without model output. A fourth candidate (Ayalon Freeway, CC BY-SA 3.0) was excluded because
its camera pans.

| Clip | Source | Author | Licence | Content |
|---|---|---|---|---|
| `heldout_sendling_harras.mp4` | [Sendling Albert Rosshaupter Strasse Harras 01](https://commons.wikimedia.org/wiki/File:Sendling_Albert_Rosshaupter_Strasse_Harras_01.webmhd.webm) | J.-H. Janßen | CC BY-SA 3.0 | Fixed, daytime urban street under a railway bridge, 31.4 s, 23.98 fps |
| `heldout_avtocesta_night.mp4` | [Avtocesta](https://commons.wikimedia.org/wiki/File:Avtocesta.webm) | idioterna | CC BY 3.0 | Fixed, motorway at night (mostly headlights), 22.1 s, 30 fps |
| `heldout_a4_bautzen.mp4` | [Verkehr auf Autobahn A4 bei Bautzen (1)](https://commons.wikimedia.org/wiki/File:Verkehr_auf_Autobahn_A4_bei_Bautzen_(1).webm) | Fiver, der Hellseher | CC BY-SA 4.0 | Fixed, distant autobahn with small vehicles, 11.4 s, 29.6 fps |

The `.mp4` files are H.264 transcodes of the originals (`samples/source/heldout/`), with audio removed.

## Counting lines (chosen from a gridded preview frame at 3 s, as a user would)

| Clip | Line A → B (normalised) | Direction A | Direction B |
|---|---|---|---|
| Sendling | (0.22, 0.67) → (0.75, 0.67), across the carriageway below the underpass | Towards camera (moving down) | Away from camera |
| Avtocesta | (0.42, 0.78) → (0.82, 0.45), across both carriageways | Towards camera | Away from camera |
| A4 Bautzen | (0.62, 0.49) → (0.62, 0.59), vertical across both carriageways | Leftwards | Rightwards |

## Method

1. Run the pipeline. Its console output goes to a log file that is not read before step 3.
2. Build **blind** slit-scan images (`scripts/slit_scan.py`, `*_blind.png`), with no model events drawn. Count crossings
   per direction and record the counts in `MANUAL_COUNTS.md`, together with any ambiguous blobs.
3. Only then open the model's events (`*_with_model_events.png`, `events.csv`, `candidates.csv`) and classify each event:
   - true positive;
   - false positive;
   - missed (a manual crossing with no event);
   - ambiguous (cannot be decided from the slit and frame crops).
   Check doubtful cases on frame crops.
4. Report per clip. **No overall accuracy score.** One annotator (the developer), so this is a spot check, not a benchmark.
