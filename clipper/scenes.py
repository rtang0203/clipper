"""Split preview videos into clip-length shots with one sample frame each."""

from __future__ import annotations

import re
import subprocess
from collections.abc import Sequence
from dataclasses import dataclass
from itertools import pairwise
from pathlib import Path

from clipper.media import MediaError, require_ffmpeg
from clipper.search import SearchResult
from clipper.timestamps import TimeRange

_SCENE_THRESHOLD = 0.3
# Keep clear of the cut itself so a clip never includes a frame of the neighbouring shot.
_CUT_MARGIN_SECONDS = 0.1


@dataclass(frozen=True)
class Shot:
    """A clip-length range within a single camera shot, with a JPEG from its midpoint."""

    result: SearchResult
    time_range: TimeRange
    frame: bytes


def detect_cuts(path: Path) -> list[float]:
    """Return the timestamps where the picture changes abruptly."""
    video_filter = f"select='gt(scene,{_SCENE_THRESHOLD})',showinfo"
    stderr = _run_ffmpeg(["-i", str(path), "-an", "-vf", video_filter, "-f", "null", "-"]).stderr
    return [float(t) for t in re.findall(rb"pts_time:([\d.]+)", stderr)]


def split_shots(cuts: Sequence[float], duration: float, *, length: tuple[float, float]) -> list[TimeRange]:
    """Return clip ranges of `length` (min, max) seconds that don't cross a cut.

    Shots longer than the maximum are divided evenly, with one range centred in each part.
    """
    shortest, longest = length
    ranges: list[TimeRange] = []
    bounds = [0.0, *cuts, duration]
    for cut_in, cut_out in pairwise(bounds):
        start = cut_in + _CUT_MARGIN_SECONDS
        available = cut_out - _CUT_MARGIN_SECONDS - start
        if available < shortest:
            continue
        parts = max(1, int(available // longest))
        part_length = available / parts
        half = min(part_length, longest) / 2
        for part in range(parts):
            middle = start + part_length * (part + 0.5)
            ranges.append(TimeRange(round(middle - half, 1), round(middle + half, 1)))
    return ranges


def extract_frame(path: Path, seconds: float) -> bytes:
    """Return the frame at `seconds` as a JPEG."""
    output = ["-frames:v", "1", "-vf", "scale=out_range=pc", "-c:v", "mjpeg", "-f", "image2pipe", "-"]
    frame = _run_ffmpeg(["-ss", f"{seconds:.3f}", "-i", str(path), *output]).stdout
    if not frame:
        raise MediaError(f"No frame found at {seconds:.1f}s in {path}")
    return frame


def _run_ffmpeg(args: Sequence[str]) -> subprocess.CompletedProcess[bytes]:
    ffmpeg, _ = require_ffmpeg()
    proc = subprocess.run([ffmpeg, "-hide_banner", "-nostats", "-nostdin", *args], capture_output=True, check=False)
    if proc.returncode != 0:
        raise MediaError(f"ffmpeg failed: {proc.stderr.decode(errors='replace').strip()[-500:]}")
    return proc
