# Held-out results (code frozen at commit `3366188`; nothing changed after seeing these results)

Method and clips: see `PROTOCOL.md`. Manual counts were recorded before looking at model output: see `MANUAL_COUNTS.md`.
The supporting images and CSVs are in `evidence/`.

Classification rules:
- A **true positive (TP)** is a counted event matching a vehicle that really crossed the drawn segment in that direction.
- A **false positive (FP)** is a counted event with no such vehicle.
- A **miss** is a real crossing with no counted event.
- **Ambiguous** means it could not be decided from the slit-scan and frame crops.

**No overall accuracy score is given.** The sample is tiny, the clips are not representative, and there was one annotator.

## A4 Bautzen: distant autobahn, small vehicles, daytime

| | Leftwards | Rightwards |
|---|---|---|
| Manual (confident) | 1 | 1 |
| Model counted | 0 | 1 |
| TP / FP / miss / ambiguous | 0 / 0 / **1** / 0 | 1 / 0 / 0 / 0 |

- **Miss (red truck, ≈ 4.7 s): occlusion plus ID switch.** The red truck passed behind the blue truck while crossing. Its
  track #7 jumped onto the blue truck, and it reappeared past the line as #9, so no side change was ever observed.
  See `evidence/a4_check_red_truck_occlusion.jpg`.
- **Camera motion: "strong"** (90 px, scale 0.975–1.023). This is real: the camera shakes or pans at ≈ 10–11 s.

## Avtocesta: motorway at night (headlights and glare)

| | Towards camera | Away from camera |
|---|---|---|
| Manual (confident, as recorded blind) | 11 | 0 (up to 2 ambiguous) |
| **Manual after verification** | **12**: my blind count missed a car hidden behind a van at ≈ 6.3 s; frame crops confirm it | 0 (2 ambiguous) |
| Model counted | 10 | 0 |
| TP / FP / miss / ambiguous | **9 / 0 / 3 / 1** | 0 / 0 / 0 / 2 (unresolved tail lights near endpoint B) |

- **True positives:** 0.92, 2.63, 4.70, 5.72 (van), 6.25 (the car I first missed), 7.99, 8.71, 9.51 and 14.74 s.
- **Ambiguous (counted):** 18.81 s, a truck crossing just as the camera starts to pan. After ≈ 19 s the line no
  longer covers the same road.
- **Misses:**
  1. **≈ 0.0–0.2 s.** A car was already on the line in the first frame and was first detected only after crossing
     (#1). By design, the side a track is first seen on is never counted, so this is a clip-boundary loss.
  2. **≈ 3.0 s.** The left car of a side-by-side pair switched ID (#3 → #9) exactly at the line, so neither ID observed
     a complete side change.
  3. **≈ 10.7 s.** Track #17 was lost in headlight glare as it crossed. The car below the line had no detections for
     several frames.
- **Correctly suppressed:** a duplicate track at 5.68 s (#13, IoU 1.00 with #2 in the same frame). Without the rule the
  van would have been counted twice.
- **Rejected candidates:**
  - 12.63 s: crossed the line's extension. This matches the case I had marked ambiguous, at the line's lower end.
  - 18.47 s: during the pan.
- **Camera motion: "strong", but the estimate is unreliable at night.**
  - The reported scale 0.29 is physically impossible.
  - 66 frames were unreliable, and the median count of RANSAC inliers was 68 (about 300 in daylight).
  - The camera really does pan from ≈ 18.8 s, so the warning is right for the end of the clip.
  - Before that, the compensation used by the stationary estimate is not trustworthy.
  - No stationary episodes were reported here, so no measure was affected in this clip.
  - **New limitation:** camera-motion estimation needs static texture, which is largely absent at night.

## Sendling Harras: excluded from the counting evaluation

- The line I fixed in the protocol is almost parallel to the traffic. This is my placement error, found from the blind
  slit-scan; see `evidence/sendling_slit_21-31s_blind_line_parallel_to_traffic.png`.
- The camera is handheld and moves up to 214 px ("strong").
- I did not redraw the line and re-score.
- For the record only: the model counted 6 events. They include a cross-and-reverse by #8 0.36 s apart that was not
  suppressed, because neither crossing entered by a jump. **This is expected:** the conservative rule needs evidence
  of a box jump, and a nearly parallel line with a shaking camera produces genuine image-space reversals.
- 5 stationary episodes were reported under strong handheld motion. They were not evaluated.
- The app's "strong camera motion — treat all measures as approximate" warning fired, which is correct.

## What the held-out clips show

- **No false positives were found** among the 10 counted events that could be judged: A4 1 of 1, Avtocesta 9 of 10,
  and 1 ambiguous.
- **Recall is the weakness in hard conditions:** 4 misses. Their causes:
  - occlusion behind a larger vehicle;
  - an ID switch exactly at the line;
  - a track lost in night glare;
  - a vehicle already on the line when the clip starts.

  Track continuity causes all of them. The crossing rules do not.
- **Camera-motion grading works when there is daytime texture** (A4, Sendling). **It is unreliable at night** (Avtocesta).
- **Line placement matters.** A line roughly parallel to traffic gives a meaningless count, and the app does not detect
  that.
- **The manual reference has errors too.** My blind count missed one car hidden behind a van. Verification against
  frames is necessary, and a second annotator would be better.

## Licence of the evidence images

The images in `evidence/` are derived from the clips above and carry their licences: CC BY 3.0 (Avtocesta, idioterna),
CC BY-SA 4.0 (A4 Bautzen, Fiver, der Hellseher) and CC BY-SA 3.0 (Sendling, J.-H. Janßen). See `samples/SOURCES.md`
for the full credits. The BY-SA derivatives must be shared alike.
