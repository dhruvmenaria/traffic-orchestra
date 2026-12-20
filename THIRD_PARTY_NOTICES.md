# Third-party notices

Traffic Orchestra's own original code is licensed under Apache-2.0 (see `LICENSE`). That licence does **not** cover
the third-party components below, which are not owned by this project and keep their own licences. The project
depends on them. Licence information was checked on 2026-12-17 from each project's repository or
package metadata. Confirm it yourself before any redistribution.

## Models (downloaded at first run, not bundled)

| Component | Licence | Notes |
|---|---|---|
| RF-DETR Nano COCO checkpoint (`rf-detr-nano.pth`, from `repo.roboflow.com`, MD5-verified by `rfdetr`) | Apache-2.0 | The rf-detr README states that the Nano, Small, Medium and Large detection weights are Apache-2.0. **Atto, Femto, Pico, XLarge and 2XLarge use the Roboflow Platform Model License (PML-1.0)** and are not used here. |
| COCO category labels | CC BY 4.0 (COCO annotations) | The pretrained checkpoint was trained on COCO; only class names are shipped (inside `rfdetr`). |

## Python packages (pinned in `uv.lock` / `requirements.txt`)

| Package | Version | Licence |
|---|---|---|
| rfdetr | 1.13.2 | Apache-2.0 |
| trackers (Roboflow; ByteTrack implementation) | 2.7.1 | Apache-2.0 |
| supervision | 0.34.0 | MIT |
| torch / torchvision | 2.16.0 / 0.29.2 (CPU) | BSD-3-Clause, plus bundled third-party licences (see the wheel metadata) |
| opencv-python | 5.1.0.95 | Apache-2.0 (wheels bundle FFmpeg libraries under LGPL; see the opencv-python repo) |
| numpy, scipy | 2.5.5, 1.18.1 | BSD-3-Clause |
| fastapi, starlette, pydantic | 0.168.1, 1.10.0, 2.14.4 | MIT, BSD-3-Clause, MIT |
| uvicorn | 0.58.0 | BSD-3-Clause |
| pillow | 13.0.0 | MIT-CMU (HPND) |
| psutil | 7.2.2 | BSD-3-Clause |

The full transitive set is in `uv.lock`. Run `uv pip list` in the environment to see installed versions.

## Frontend (npm, see `frontend/package-lock.json`)

| Package | Licence |
|---|---|
| next 16.5.3, react / react-dom 19.3.1 | MIT |
| tailwindcss 4.3.x | MIT |
| typescript, eslint, eslint-config-next | Apache-2.0, MIT, MIT |
| sharp 0.35.6 (optional dependency of Next.js, installed by `npm ci`) | Apache-2.0; its prebuilt libvips binaries (`@img/sharp-libvips-*`) are **LGPL-3.0-or-later**. Only the build toolchain uses them. They are not committed and not included in the static export that the app serves. |

The full transitive set (433 packages, checked on 2026-12-20) is in `frontend/package-lock.json`. Apart from the
libvips binaries above, all of them use permissive licences.

## Bundled assets

| Asset | Licence |
|---|---|
| Inter typeface v4.1 (`backend/traffic_orchestra/assets/fonts/*.ttf`, `frontend/app/fonts/InterVariable.woff2`) © The Inter Project Authors | SIL Open Font License 1.1. The full text is next to the fonts (`Inter-LICENSE.txt`). |

## External tools (not bundled)

| Tool | Licence |
|---|---|
| FFmpeg / ffprobe | LGPL-2.1+ or GPL-2+, depending on the build. Gyan.dev "full" builds (used in development) are GPL because they include libx264. Traffic Orchestra calls FFmpeg as a separate program and does not distribute it. |
| libx264 (inside FFmpeg) | GPL-2.0+ |

## Referenced but not used

- **Ultralytics YOLO** is AGPL-3.0, or needs an Ultralytics Enterprise licence for closed-source or commercial
  use (<https://www.ultralytics.com/license>). It was evaluated as an alternative in RESEARCH.md and is not a dependency.
- **The original ByteTrack** (FoundationVision/ByteTrack) is MIT and served as the algorithm reference. The maintained
  `trackers` implementation is used instead.

## Sample footage

See `samples/SOURCES.md` for every clip, its author and licence. In summary:
- The demo uses only the public-domain E18 Lysaker clip by Kjetil_r.
- The held-out evidence images in `research/heldout/evidence/` derive from CC BY 3.0 (idioterna) and CC BY-SA
  3.0 / 4.0 (J.-H. Janßen; Fiver, der Hellseher) clips. Credit them as listed in `samples/SOURCES.md`, and share
  the BY-SA derivatives alike.
- The CC BY-NC-ND 4.0 Madison intersection clip (Stephanie Huang) was used for private validation only. It is not
  in git, and no derivative of it is committed or published.
- Footage is not redistributed in this repository: `samples/` media files are gitignored.
- The images in `demo/` and `research/validation/` are frames and plots derived from the public-domain E18 clip.
