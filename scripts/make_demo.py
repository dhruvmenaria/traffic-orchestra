"""Build the public portfolio demo: an excerpt of comparison.mp4 followed by an end card that states the test scope.

The card text describes ONE specific run: the E18 Lysaker clip (public domain), which is also the development clip
the thresholds were tuned on. The script refuses to build if the job's counts no longer match the manual reference,
because the card says they do. For any other footage, rewrite the card lines and check that the footage licence
allows publishing derived (annotated) video. Never use the CC BY-NC-ND Madison clip or its outputs here.

  python scripts/make_demo.py demo/e18_lysaker_02 --out demo/traffic_orchestra_demo.mp4

FFmpeg is called with argument lists only (no shell).
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from traffic_orchestra.style import AMBER, BG, CYAN, MUTED, PANEL_EDGE, TEXT, VIOLET  # noqa: E402

FONTS = ROOT / "backend" / "traffic_orchestra" / "assets" / "fonts"
W, H, FPS = 1920, 1080, 30

# Manual slit-scan count of the full E18 clip (RESEARCH.md, "Real-video validation"). One annotator, one clip.
MANUAL_REFERENCE = {"Towards camera": 25, "Away from camera": 19}
EXPECTED_SHA256 = "de192069528f8fa6ccea2439cc7276fe9321af48fc93d84e482210359fe69865"  # samples/e18_lysaker_02.mp4


def font(name: str, size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(FONTS / name), size)


def wrap(text: str, f: ImageFont.FreeTypeFont, max_w: int) -> list[str]:
    lines, cur = [], ""
    for word in text.split(" "):  # not split(): it would also break at no-break spaces
        trial = f"{cur} {word}".strip()
        if f.getlength(trial) <= max_w or not cur:
            cur = trial
        else:
            lines.append(cur)
            cur = word
    if cur:
        lines.append(cur)
    return lines


def card_rows(summary: dict, clip_end: float) -> list[tuple[str, str, str]]:
    by_dir = summary["crossings"]["by_direction"]
    cam = summary["camera_motion"]
    dur = summary["clip"]["duration_s"]
    fps = summary["processing"]["processing_fps"]
    towards, away = by_dir["Towards camera"], by_dir["Away from camera"]
    return [
        ("FOOTAGE", CYAN,
         "E18 at Lysaker, Norway, by Kjetil_r (Wikimedia Commons). Public domain. Audio removed."),
        ("TUNED ON THIS", AMBER,
         f"Development clip: thresholds were tuned on it. Full-clip counts ({towards} towards, {away} away) "
         "match a manual count, so this is a regression check, not validation."),
        ("HELD-OUT", VIOLET,
         "Two unseen clips, hand-counted before viewing results: no false positives found, 4\u00a0misses "
         "(occlusion, ID switch, night glare, clip start). No accuracy score is claimed."),
        ("CAMERA", AMBER,
         f"The camera drifts up to {cam['max_displacement_px']:.0f}\u00a0px. The counting line is fixed to the image, "
         "not the road; only stationary episodes are motion-compensated."),
        ("THIS RUN", MUTED,
         f"RF-DETR Nano + ByteTrack on a laptop CPU ({fps:g}\u00a0frames/s). "
         f"Real-time playback of 0\u2013{clip_end:g}\u00a0s of the {dur:g}\u00a0s clip."),
    ]


def draw_card(summary: dict, clip_end: float, path: Path) -> None:
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    f_brand, f_title = font("Inter-SemiBold.ttf", 26), font("InterDisplay-Bold.ttf", 58)
    f_lbl, f_body, f_foot = font("Inter-SemiBold.ttf", 22), font("Inter-Medium.ttf", 30), font("Inter-Medium.ttf", 22)
    x0, x_text, right = 140, 470, W - 140
    d.text((x0, 96), "TRAFFIC ORCHESTRA", font=f_brand, fill=CYAN)
    d.text((x0 + f_brand.getlength("TRAFFIC ORCHESTRA") + 22, 96), "test scope", font=f_brand, fill=MUTED)
    d.text((x0, 150), "What this demo shows, and what it does not", font=f_title, fill=TEXT)
    y = 300
    for i, (label, colour, body) in enumerate(card_rows(summary, clip_end)):
        if i:
            d.line([(x0, y - 22), (right, y - 22)], fill=PANEL_EDGE, width=2)
        d.text((x0, y + 6), label, font=f_lbl, fill=colour)
        for line in wrap(body, f_body, right - x_text):
            d.text((x_text, y), line, font=f_body, fill=TEXT)
            y += 44
        y += 40
    if y > H - 110:
        raise SystemExit(f"end card text overflows ({y}px); shorten the rows")
    d.text((x0, H - 92), "Counts are line crossings of tracked boxes in image space. No speeds, plates or faces. "
           "Evidence: RESEARCH.md and research/heldout/.", font=f_foot, fill=MUTED)
    img.save(path)


def tool(name: str) -> str:
    p = shutil.which(name)
    if not p:
        raise SystemExit(f"{name} not found on PATH")
    return p


def probe(path: Path) -> dict:
    out = subprocess.run([tool("ffprobe"), "-v", "error", "-count_frames", "-select_streams", "v:0", "-show_entries",
                          "stream=codec_name,pix_fmt,width,height,r_frame_rate,nb_read_frames:format=duration",
                          "-of", "json", str(path)], capture_output=True, text=True, check=True).stdout
    j = json.loads(out)
    return {**j["streams"][0], "duration": float(j["format"]["duration"])}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("outputs", help="folder with comparison.mp4, summary.json and run_manifest.json "
                                    "(a job folder's outputs/ also works)")
    ap.add_argument("--out", default=str(ROOT / "demo" / "traffic_orchestra_demo.mp4"))
    ap.add_argument("--clip-end", type=float, default=24.4, help="seconds of comparison.mp4 to keep, from 0")
    ap.add_argument("--card-s", type=float, default=5.2, help="end-card duration")
    ap.add_argument("--fade-s", type=float, default=0.4)
    args = ap.parse_args()

    src = Path(args.outputs)
    if (src / "outputs").is_dir():
        src = src / "outputs"
    summary = json.loads((src / "summary.json").read_text(encoding="utf-8"))
    manifest = json.loads((src / "run_manifest.json").read_text(encoding="utf-8"))
    if manifest["source"]["sha256"] != EXPECTED_SHA256:
        raise SystemExit("This job is not the E18 Lysaker clip; the end card would be false. Rewrite card_rows().")
    counts = summary["crossings"]["by_direction"]
    if {k: counts.get(k) for k in MANUAL_REFERENCE} != MANUAL_REFERENCE:
        raise SystemExit(f"Counts {counts} differ from the manual reference {MANUAL_REFERENCE}; "
                         "the end card would be false.")
    total = args.clip_end + args.card_s
    if not 20 <= total <= 30:
        raise SystemExit(f"demo would be {total:.1f} s; keep it within 20-30 s")
    if args.clip_end > summary["clip"]["duration_s"]:
        raise SystemExit("--clip-end is past the end of the clip")

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    card_png = out.with_name(out.stem + "_endcard.png")
    draw_card(summary, args.clip_end, card_png)

    n_clip, n_card = round(args.clip_end * FPS), round(args.card_s * FPS)
    colour = "0x" + BG.lstrip("#")
    fade_out_at = args.clip_end - args.fade_s
    graph = (
        f"[0:v]trim=end_frame={n_clip},setpts=PTS-STARTPTS,scale={W}:{H},setsar=1,format=yuv420p,"
        f"fade=t=in:st=0:d=0.3:color={colour},fade=t=out:st={fade_out_at:.3f}:d={args.fade_s}:color={colour}[a];"
        f"[1:v]fps={FPS},trim=end_frame={n_card},setpts=PTS-STARTPTS,setsar=1,format=yuv420p,"
        f"fade=t=in:st=0:d={args.fade_s}:color={colour}[b];"
        "[a][b]concat=n=2:v=1:a=0[v]"
    )
    with tempfile.TemporaryDirectory() as tmp:
        partial = Path(tmp) / "demo.mp4"
        cmd = [tool("ffmpeg"), "-hide_banner", "-v", "error", "-y",
               "-i", str(src / "comparison.mp4"),
               "-loop", "1", "-framerate", str(FPS), "-t", f"{args.card_s + 0.5}", "-i", str(card_png),
               "-filter_complex", graph, "-map", "[v]", "-an",
               "-c:v", "libx264", "-preset", "slow", "-crf", "18", "-pix_fmt", "yuv420p",
               "-r", str(FPS), "-movflags", "+faststart", str(partial)]
        subprocess.run(cmd, check=True)
        dec = subprocess.run([tool("ffmpeg"), "-hide_banner", "-v", "error", "-i", str(partial), "-f", "null", "-"],
                             capture_output=True, text=True)
        if dec.returncode or dec.stderr.strip():
            raise SystemExit(f"decode check failed: {dec.stderr.strip()[:400]}")
        shutil.move(str(partial), out)

    p = probe(out)
    frames = int(p["nb_read_frames"])
    ok = (frames == n_clip + n_card and p["codec_name"] == "h264" and p["pix_fmt"] == "yuv420p"
          and (p["width"], p["height"]) == (W, H) and 20 <= frames / FPS <= 30)
    print(json.dumps({"out": str(out), "end_card": str(card_png), "frames": frames,
                      "expected_frames": n_clip + n_card, "seconds": round(frames / FPS, 3),
                      "container_duration_s": p["duration"], "codec": p["codec_name"], "pix_fmt": p["pix_fmt"],
                      "size": f"{p['width']}x{p['height']}", "bytes": out.stat().st_size, "ok": ok}, indent=1))
    if not ok:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
