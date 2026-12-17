"""FFmpeg / ffprobe wrappers. Every command is an argument list - never a shell string.

The pipeline never decodes the user's upload directly. It first produces a *working copy*:
  * the first video stream only (audio, subtitles and data are dropped),
  * display rotation applied (ffmpeg autorotate), so stored pixels are upright,
  * scaled so the long side <= working_max_side (even dimensions, square pixels),
  * constant frame rate = min(source average fps, max_fps) via the fps filter,
  * H.264 yuv420p.
Frame i of the working copy is at exactly t = i / fps. Every coordinate in the app refers to it.
"""

from __future__ import annotations

import json
import math
import os
import re
import shutil
import subprocess
from dataclasses import asdict, dataclass
from fractions import Fraction
from pathlib import Path
from typing import Iterator

import numpy as np

ALLOWED_FORMATS = {"mov", "mp4", "m4a", "3gp", "3g2", "mj2"}  # ffprobe's mov/mp4 demuxer family
_CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0


class MediaError(Exception):
    """User-facing media problem (corrupt, unsupported, too long...)."""


def _tool(name: str) -> str:
    path = shutil.which(name)
    if not path:
        raise MediaError(f"{name} was not found on PATH. Install FFmpeg (see README).")
    return path


def run_tool(args: list[str], timeout: float | None = 120) -> subprocess.CompletedProcess:
    return subprocess.run(args, capture_output=True, text=True, timeout=timeout, creationflags=_CREATE_NO_WINDOW,
                          stdin=subprocess.DEVNULL)


def ffmpeg_version() -> str:
    out = run_tool([_tool("ffmpeg"), "-hide_banner", "-version"], timeout=20).stdout
    return out.splitlines()[0] if out else "unknown"


def pick_h264_encoder() -> str:
    """Return an available H.264 encoder (libx264 preferred). Raises if none is usable."""
    out = run_tool([_tool("ffmpeg"), "-hide_banner", "-encoders"], timeout=20).stdout
    for enc in ("libx264", "libopenh264", "h264_mf"):
        if re.search(rf"^\s*V\S*\s+{enc}\s", out, re.MULTILINE):
            return enc
    raise MediaError("No H.264 encoder found in this FFmpeg build (need libx264, libopenh264 or h264_mf).")


def encoder_args(encoder: str, fps: str, crf: int = 20) -> list[str]:
    common = ["-pix_fmt", "yuv420p", "-movflags", "+faststart", "-r", fps]
    if encoder == "libx264":
        return ["-c:v", "libx264", "-preset", "veryfast", "-crf", str(crf), "-profile:v", "high", *common]
    if encoder == "libopenh264":
        return ["-c:v", "libopenh264", "-b:v", "8M", *common]
    return ["-c:v", encoder, "-b:v", "8M", *common]


@dataclass
class ProbeResult:
    format_name: str
    container_duration_s: float
    size_bytes: int
    codec: str
    width: int  # coded width
    height: int
    display_width: int  # after rotation
    display_height: int
    rotation: int  # degrees clockwise to display (0/90/180/270)
    avg_fps: float
    avg_fps_rational: str
    r_fps_rational: str
    variable_frame_rate: bool
    frame_interval_irregular_frac: float | None  # share of sampled frame intervals >20% off the median
    has_audio: bool
    nb_frames_reported: int | None
    pix_fmt: str | None

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "ProbeResult":
        """Tolerates metadata stored by earlier versions (renamed / missing fields)."""
        from dataclasses import fields

        names = {f.name for f in fields(cls)}
        clean = {k: v for k, v in d.items() if k in names}
        clean.setdefault("frame_interval_irregular_frac", None)
        return cls(**clean)


def _parse_rate(s: str | None) -> Fraction | None:
    if not s or s in ("0/0", "N/A"):
        return None
    try:
        fr = Fraction(s)
        return fr if fr > 0 else None
    except (ValueError, ZeroDivisionError):
        return None


def _rotation_of(stream: dict) -> int:
    rot = 0
    for sd in stream.get("side_data_list", []) or []:
        if "rotation" in sd:
            try:
                rot = int(round(float(sd["rotation"])))
            except (TypeError, ValueError):
                pass
    if not rot:
        try:
            rot = -int(stream.get("tags", {}).get("rotate", 0))
        except (TypeError, ValueError):
            rot = 0
    # ffprobe's display-matrix rotation is counter-clockwise-positive; convert to clockwise 0..359.
    return (-rot) % 360


def probe(path: Path) -> ProbeResult:
    res = run_tool([_tool("ffprobe"), "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)])
    if res.returncode != 0:
        raise MediaError("The file could not be read as a video (ffprobe failed). It may be corrupt or not a video.")
    try:
        info = json.loads(res.stdout or "{}")
    except json.JSONDecodeError as exc:
        raise MediaError("Unreadable media metadata.") from exc
    fmt = info.get("format", {})
    fmt_names = set((fmt.get("format_name") or "").split(","))
    if not fmt_names & ALLOWED_FORMATS:
        raise MediaError(f"Unsupported container '{fmt.get('format_name')}'. Upload an MP4 or MOV file.")
    vstreams = [s for s in info.get("streams", []) if s.get("codec_type") == "video"
                and not (s.get("disposition", {}) or {}).get("attached_pic")]
    if not vstreams:
        raise MediaError("No video stream found in the file.")
    v = vstreams[0]
    w, h = int(v.get("width") or 0), int(v.get("height") or 0)
    if w <= 0 or h <= 0 or not v.get("codec_name"):
        raise MediaError("The video stream has no usable dimensions or codec.")
    rot = _rotation_of(v)
    dw, dh = (h, w) if rot in (90, 270) else (w, h)
    avg = _parse_rate(v.get("avg_frame_rate")) or _parse_rate(v.get("r_frame_rate"))
    if avg is None:
        raise MediaError("Could not determine the frame rate.")
    dur = float(fmt.get("duration") or v.get("duration") or 0.0)
    if dur <= 0:
        raise MediaError("Could not determine the duration.")
    nb = v.get("nb_frames")
    irr = _frame_interval_irregularity(path)
    r = _parse_rate(v.get("r_frame_rate"))
    vfr = (irr is not None and irr > 0.02) or (r is not None and abs(float(r) - float(avg)) / float(avg) > 0.02)
    return ProbeResult(
        format_name=fmt.get("format_name", ""), container_duration_s=dur, size_bytes=int(fmt.get("size") or path.stat().st_size),
        codec=v["codec_name"], width=w, height=h, display_width=dw, display_height=dh, rotation=rot,
        avg_fps=float(avg), avg_fps_rational=f"{avg.numerator}/{avg.denominator}",
        r_fps_rational=v.get("r_frame_rate", ""), variable_frame_rate=bool(vfr), frame_interval_irregular_frac=irr,
        has_audio=any(s.get("codec_type") == "audio" for s in info.get("streams", [])),
        nb_frames_reported=int(nb) if nb and str(nb).isdigit() else None, pix_fmt=v.get("pix_fmt"),
    )


def _frame_interval_irregularity(path: Path, packets: int = 300) -> float | None:
    """Sample presentation timestamps of the first packets; return the share of irregular intervals."""
    res = run_tool([_tool("ffprobe"), "-v", "error", "-select_streams", "v:0", "-read_intervals", f"%+#{packets}",
                    "-show_entries", "packet=pts_time", "-of", "csv=p=0", str(path)], timeout=60)
    if res.returncode != 0:
        return None
    pts = sorted(float(x) for x in re.findall(r"^-?[\d.]+", res.stdout, re.MULTILINE))
    # Packets arrive in decode order; with B-frames the last presentation times of the window are not read yet,
    # which would leave artificial gaps at the tail. Drop a reorder margin before measuring.
    pts = pts[:-16] if len(pts) > 40 else pts
    if len(pts) < 10:
        return None
    d = np.diff(pts)
    d = d[d > 0]
    if d.size < 5:
        return None
    med = float(np.median(d))
    irregular = float(np.mean(np.abs(d - med) > 0.2 * med))  # share of intervals >20% off the median
    return irregular


def check_decodable(path: Path, frames: int = 5) -> None:
    res = run_tool([_tool("ffmpeg"), "-v", "error", "-nostdin", "-i", str(path), "-map", "0:v:0", "-frames:v", str(frames),
                    "-f", "null", "-"], timeout=60)
    if res.returncode != 0:
        msg = (res.stderr or "").strip().splitlines()[-1:] or ["unknown error"]
        raise MediaError(f"The video could not be decoded: {msg[0][:200]}")


def target_fps(probe_res: ProbeResult, max_fps: float) -> Fraction:
    src = Fraction(probe_res.avg_fps_rational)
    if probe_res.variable_frame_rate:
        src = Fraction(round(float(src) * 1000), 1000).limit_denominator(1001)
    if float(src) <= max_fps:
        return src
    return Fraction(max_fps).limit_denominator(1001)


def working_size(display_w: int, display_h: int, max_side: int) -> tuple[int, int]:
    scale = min(1.0, max_side / max(display_w, display_h))
    w = max(2, int(round(display_w * scale / 2)) * 2)
    h = max(2, int(round(display_h * scale / 2)) * 2)
    return w, h


def fraction_str(fr: Fraction) -> str:
    return f"{fr.numerator}/{fr.denominator}"


def normalise(src: Path, dst: Path, width: int, height: int, fps: Fraction, encoder: str,
              cancel_check=None, timeout: float = 1800) -> None:
    """Create the constant-frame-rate working copy. Autorotation is ffmpeg's default for decoding."""
    tmp = dst.with_suffix(".partial.mp4")
    args = [
        _tool("ffmpeg"), "-nostdin", "-v", "error", "-y", "-i", str(src),
        "-map", "0:v:0", "-an", "-sn", "-dn", "-map_metadata", "-1",
        "-vf", f"fps={fraction_str(fps)},scale={width}:{height}:flags=bicubic,setsar=1,format=yuv420p",
        "-fps_mode", "cfr",
        *encoder_args(encoder, fraction_str(fps), crf=17),
        str(tmp),
    ]
    _run_cancellable(args, cancel_check, timeout)
    os.replace(tmp, dst)


def extract_frame(src: Path, dst: Path, at_s: float, width: int, height: int) -> None:
    """Representative frame using the same rotation + scale chain as the working copy."""
    res = run_tool([
        _tool("ffmpeg"), "-nostdin", "-v", "error", "-y", "-ss", f"{max(0.0, at_s):.3f}", "-i", str(src),
        "-frames:v", "1", "-vf", f"scale={width}:{height}:flags=bicubic,setsar=1", "-q:v", "3", str(dst),
    ], timeout=60)
    if res.returncode != 0 or not dst.exists():
        raise MediaError("Could not extract a preview frame.")


def count_frames(path: Path) -> int:
    res = run_tool([_tool("ffprobe"), "-v", "error", "-select_streams", "v:0", "-count_packets",
                    "-show_entries", "stream=nb_read_packets", "-of", "csv=p=0", str(path)], timeout=120)
    try:
        return int(res.stdout.strip().split(",")[0])
    except (ValueError, IndexError) as exc:
        raise MediaError("Could not count frames of the working copy.") from exc


def verify_output(path: Path) -> dict:
    """ffprobe an exported MP4 and decode it fully; returns facts for the manifest."""
    res = run_tool([_tool("ffprobe"), "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)])
    if res.returncode != 0:
        raise MediaError(f"Exported file {path.name} is not readable.")
    info = json.loads(res.stdout)
    v = next(s for s in info["streams"] if s.get("codec_type") == "video")
    dec = run_tool([_tool("ffmpeg"), "-v", "error", "-nostdin", "-i", str(path), "-f", "null", "-"], timeout=600)
    return {
        "codec": v.get("codec_name"), "profile": v.get("profile"), "pix_fmt": v.get("pix_fmt"),
        "width": v.get("width"), "height": v.get("height"), "frames": int(v.get("nb_frames") or 0),
        "duration_s": round(float(info["format"].get("duration") or 0), 3),
        "faststart": _moov_before_mdat(path), "decodes_cleanly": dec.returncode == 0 and not dec.stderr.strip(),
        "audio": any(s.get("codec_type") == "audio" for s in info["streams"]),
        "size_bytes": path.stat().st_size,
    }


def _moov_before_mdat(path: Path) -> bool:
    with open(path, "rb") as fh:
        pos = 0
        size = path.stat().st_size
        while pos < size:
            fh.seek(pos)
            hdr = fh.read(16)
            if len(hdr) < 8:
                return False
            box = int.from_bytes(hdr[:4], "big")
            kind = hdr[4:8]
            if kind == b"moov":
                return True
            if kind == b"mdat":
                return False
            if box == 1:
                box = int.from_bytes(hdr[8:16], "big")
            if box < 8:
                return False
            pos += box
    return False


def _run_cancellable(args: list[str], cancel_check, timeout: float) -> None:
    import time

    proc = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL,
                            creationflags=_CREATE_NO_WINDOW)
    start = time.monotonic()
    try:
        while True:
            try:
                _, err = proc.communicate(timeout=0.25)
                break
            except subprocess.TimeoutExpired:
                if cancel_check is not None and cancel_check():
                    proc.kill()
                    proc.wait()
                    raise Cancelled()
                if time.monotonic() - start > timeout:
                    proc.kill()
                    proc.wait()
                    raise MediaError("FFmpeg timed out.")
    finally:
        if proc.poll() is None:
            proc.kill()
    if proc.returncode != 0:
        tail = (err or b"").decode("utf-8", "replace").strip().splitlines()[-3:]
        raise MediaError("FFmpeg failed: " + " | ".join(tail)[:400])


class Cancelled(Exception):
    pass


class FrameReader:
    """Streams BGR frames from a video through an ffmpeg pipe (constant memory)."""

    def __init__(self, path: Path, width: int, height: int):
        self.w, self.h = width, height
        self._size = width * height * 3
        self.proc = subprocess.Popen(
            [_tool("ffmpeg"), "-nostdin", "-v", "error", "-i", str(path), "-map", "0:v:0", "-f", "rawvideo",
             "-pix_fmt", "bgr24", "-"],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, bufsize=self._size * 2,
            creationflags=_CREATE_NO_WINDOW,
        )

    def __iter__(self) -> Iterator[np.ndarray]:
        assert self.proc.stdout is not None
        while True:
            buf = self.proc.stdout.read(self._size)
            if len(buf) < self._size:
                return
            yield np.frombuffer(buf, np.uint8).reshape(self.h, self.w, 3)

    def close(self) -> None:
        if self.proc.poll() is None:
            self.proc.kill()
        self.proc.wait()
        if self.proc.stdout:
            self.proc.stdout.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


class GrayFrameReader:
    """Streams downscaled grayscale frames (FFmpeg does the scaling) - cheap input for motion estimation."""

    def __init__(self, path: Path, width: int, height: int):
        self.w, self.h = width, height
        self._size = width * height
        self.proc = subprocess.Popen(
            [_tool("ffmpeg"), "-nostdin", "-v", "error", "-i", str(path), "-map", "0:v:0",
             "-vf", f"scale={width}:{height}:flags=area,format=gray", "-f", "rawvideo", "-pix_fmt", "gray", "-"],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, bufsize=self._size * 4,
            creationflags=_CREATE_NO_WINDOW,
        )

    def __iter__(self) -> Iterator[np.ndarray]:
        assert self.proc.stdout is not None
        while True:
            buf = self.proc.stdout.read(self._size)
            if len(buf) < self._size:
                return
            yield np.frombuffer(buf, np.uint8).reshape(self.h, self.w)

    def close(self) -> None:
        if self.proc.poll() is None:
            self.proc.kill()
        self.proc.wait()
        if self.proc.stdout:
            self.proc.stdout.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


class FrameWriter:
    """Encodes BGR frames to a browser-playable MP4 through an ffmpeg pipe. Writes to a .partial file and
    renames on success, so a cancelled or failed render never leaves a truncated file under the final name."""

    def __init__(self, path: Path, width: int, height: int, fps: str, encoder: str, crf: int = 20):
        if width % 2 or height % 2:
            raise ValueError("yuv420p needs even dimensions")
        self.path = path
        self.tmp = path.with_suffix(".partial.mp4")
        self.w, self.h = width, height
        self.proc = subprocess.Popen(
            [_tool("ffmpeg"), "-nostdin", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "bgr24",
             "-s", f"{width}x{height}", "-framerate", fps, "-i", "-", *encoder_args(encoder, fps, crf), str(self.tmp)],
            stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, creationflags=_CREATE_NO_WINDOW,
        )

    def write(self, frame: np.ndarray) -> None:
        assert self.proc.stdin is not None
        if frame.shape != (self.h, self.w, 3):
            raise ValueError(f"frame shape {frame.shape} != {(self.h, self.w, 3)}")
        try:
            self.proc.stdin.write(np.ascontiguousarray(frame).tobytes())
        except (BrokenPipeError, OSError) as exc:
            err = self.proc.stderr.read().decode("utf-8", "replace") if self.proc.stderr else ""
            raise MediaError(f"Encoder stopped unexpectedly: {err.strip()[-300:]}") from exc

    def finish(self) -> None:
        assert self.proc.stdin is not None
        self.proc.stdin.close()
        err = self.proc.stderr.read().decode("utf-8", "replace") if self.proc.stderr else ""
        rc = self.proc.wait()
        if rc != 0:
            raise MediaError(f"Encoding failed: {err.strip()[-300:]}")
        os.replace(self.tmp, self.path)

    def abort(self) -> None:
        if self.proc.poll() is None:
            self.proc.kill()
        self.proc.wait()
        try:
            self.tmp.unlink(missing_ok=True)
        except OSError:
            pass


def free_disk_bytes(path: Path) -> int:
    return shutil.disk_usage(path).free


def human_duration(s: float) -> str:
    m, sec = divmod(max(0.0, s), 60)
    return f"{int(m):02d}:{sec:04.1f}"


def is_finite_positive(x: float) -> bool:
    return math.isfinite(x) and x > 0
