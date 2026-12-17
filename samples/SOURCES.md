# Sample footage — sources and licences

All clips were downloaded from Wikimedia Commons on 2026-12-17. Licence data comes from the Commons API
(`prop=imageinfo&iiprop=extmetadata`). The `.mp4` files are H.264/AAC transcodes of the originals in
`source/` (`ffmpeg -c:v libx264 -crf 18 -pix_fmt yuv420p -c:a aac -movflags +faststart`). The app only
accepts MP4 and MOV.

| File | Original | Author | Licence | Notes |
|---|---|---|---|---|
| `e18_lysaker_02.mp4` | [File:E18-Lysaker (02).ogv](https://commons.wikimedia.org/wiki/File:E18-Lysaker_(02).ogv), 1280×720, 30 fps, 30.4 s | Kjetil_r | **Public domain** | Primary validation and demo clip. Elevated view of the E18 at Lysaker (Norway). The camera drifts about 56 px right and 60 px up over the clip (measured), with slight shake and zoom. |
| `e18_lysaker_01.mp4` | [File:E18-Lysaker (01).ogv](https://commons.wikimedia.org/wiki/File:E18-Lysaker_(01).ogv), 1280×720, 30 fps, 9.7 s | Kjetil_r | **Public domain** | Used for the cancellation and restart tests. |
| `jalan_teknika_selatan.mp4` | [File:Looking Down at Jalan Teknika Selatan.webm](https://commons.wikimedia.org/wiki/File:Looking_Down_at_Jalan_Teknika_Selatan.webm), 1920×1080, 25 fps, 28.3 s | Joaquim Baeta | **CC BY 4.0** — attribution required | Not used for validation: it is a ground-level close-up, and the camera moves partway through. |

### Downloaded on 2026-12-18 (motion stress tests, not used for counting validation)

| File | Original | Author | Licence | Notes |
|---|---|---|---|---|
| `berlin_zoo_crossroads_72-102s.mp4` (30 s excerpt, 1280 px, no audio) | [File:(2026-03-21) Crossroads Berlin Zoological Garden station.webm](https://commons.wikimedia.org/wiki/File:(2026-03-21)_Crossroads_Berlin_Zoological_Garden_station.webm), 1920×1080 AV1, 145 s | Roy Zuo | **CC BY-SA 4.0**: attribution, and derivatives must be shared alike | Handheld night footage. Used only to test camera-motion estimation. |
| `source/mexico_city_traffic_control.ogv` | [File:Traffic control in Mexico City.ogv](https://commons.wikimedia.org/wiki/File:Traffic_control_in_Mexico_City.ogv), 480×360, 113 s | Uwebart | **CC BY-SA 3.0** | Handheld, ground level. Unsuitable; kept only as the record of the search. |

### Validation-only footage (not redistributable as derivatives)

| File | Original | Author | Licence | Notes |
|---|---|---|---|---|
| `madison_kings_A_0-60s.mov`, `madison_kings_B_78-138s.mov` (stream-copy cuts), `source/madison_kings_1080p.MOV` | [Madison Ave. & Kings Rd. Traffic Light Intersection EXT Shot](https://archive.org/details/madison-ave-kings-rd-intersection), 1920×1080 HEVC, 138 s | Stephanie Huang | **CC BY-NC-ND 4.0** | Tripod shot of a signalised intersection, used for stationary and crossing validation (RESEARCH.md §9c). **Do not publish annotated versions**, because ND forbids derivatives, and do not use it commercially. |

If you publish material derived from the CC BY 4.0 clip, credit it as:
"Looking Down at Jalan Teknika Selatan" by Joaquim Baeta, CC BY 4.0, via Wikimedia Commons.
