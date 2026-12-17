# Manual counts — recorded BEFORE looking at any model output (2026-12-18)

These counts come from the blind slit-scan images plus frame tiles around the line at 0.25–0.4 s steps
(`scripts/slit_scan.py`, `scripts/validation_tiles.py`). Neither shows detections or tracks. The annotator is the
developer only, so these are a single person's judgement.

## A4 Bautzen (`heldout_a4_bautzen.mp4`, 11.4 s)

| Direction | Confident crossings | Ambiguous |
|---|---|---|
| A — Leftwards | **1**: red/orange truck at ≈ 4.7 s | 0 |
| B — Rightwards | **1**: blue truck at ≈ 3.8 s | 0 |

- A small car on the far left at 0.0–0.8 s drives away from the line and does not cross it.
- The camera shakes or pans at ≈ 10.2–11.4 s. No vehicle is near the line then.

## Avtocesta, night (`heldout_avtocesta_night.mp4`, 22.1 s)

| Direction | Confident crossings | Ambiguous |
|---|---|---|
| A — Towards camera | **11**: ≈ 0.2, 1.2, 3.3 (two cars side by side), 5.2, 6.1 (truck), 8.0, 8.8, 9.6, 10.7, 15.0 s | 2: a car at the line's lower end at ≈ 13.0 s; a car at ≈ 18.8 s, just as the camera starts to pan |
| B — Away from camera | **0** | up to 2: tail lights passing near endpoint B at ≈ 1.7 and ≈ 3.0 s. I cannot tell whether they cross inside the segment |

- The only visible features are headlights and their glare on the wet road.
- **The camera pans from ≈ 18.8 s to the end**, and the view changes completely. Events from ≈ 19 s on are measured
  against a line that no longer covers the same road.

## Sendling Harras (`heldout_sendling_harras.mp4`, 31.4 s): **excluded from counting evaluation**

- **Protocol deviation (my error, found from the blind slit before seeing any model output):** the line I drew at
  y = 0.67 is almost parallel to the traffic. Near the camera, vehicles move diagonally from left to right, so they
  travel *along* the line, and the slit-scan shows long arcs instead of crossings.
- **The camera is also handheld:** strong motion of up to 214 px, and a pedestrian's arm enters the frame.
- I did **not** redraw the line and re-score, because that would choose the evaluation after seeing the data. The clip is
  reported only for the app's camera-motion warning.
