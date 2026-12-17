"""Generated test media (FFmpeg lavfi test patterns). Not traffic footage; used only to test media handling."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

FFMPEG = shutil.which("ffmpeg")
needs_ffmpeg = pytest.mark.skipif(FFMPEG is None, reason="FFmpeg not on PATH")


def run(args: list[str]) -> None:
    subprocess.run([FFMPEG, "-v", "error", "-y", *args], check=True, stdin=subprocess.DEVNULL)


def make_clip(path: Path, seconds: float = 3.0, size: str = "640x360", rate: int = 30, audio: bool = False) -> Path:
    args = ["-f", "lavfi", "-i", f"testsrc2=size={size}:rate={rate}:duration={seconds}"]
    if audio:
        args += ["-f", "lavfi", "-i", f"sine=frequency=440:duration={seconds}"]
    args += ["-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p"]
    if audio:
        args += ["-c:a", "aac", "-shortest"]
    run([*args, str(path)])
    return path


def make_rotated(src: Path, dst: Path, degrees: int = 90) -> Path:
    """Stream-copy with a display-matrix rotation (as phones write portrait video)."""
    run(["-display_rotation:v:0", str(degrees), "-i", str(src), "-c", "copy", str(dst)])
    return dst


def make_vfr(path: Path, seconds: float = 4.0) -> Path:
    """Irregular frame intervals: drop an uneven subset of 30 fps frames and keep original timestamps."""
    run(["-f", "lavfi", "-i", f"testsrc2=size=640x360:rate=30:duration={seconds}",
         "-vf", r"select='not(eq(mod(n\,5)\,1))*not(eq(mod(n\,7)\,3))'", "-fps_mode", "vfr",
         "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(path)])
    return path
