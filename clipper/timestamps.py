"""Timestamp and time-range parsing and formatting."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass

_TIME_RE = re.compile(r"^(?:(\d+):)?(?:(\d+):)?(\d+(?:\.\d+)?)$")


@dataclass(frozen=True)
class TimeRange:
    """A clip time range in seconds. `end=None` means until end of video."""

    start: float
    end: float | None

    def __post_init__(self) -> None:
        if math.isnan(self.start) or math.isinf(self.start) or self.start < 0:
            raise ValueError(f"Start time must be >= 0, got {self.start}")
        if self.end is not None:
            if math.isnan(self.end) or math.isinf(self.end):
                raise ValueError(f"End time must be finite, got {self.end}")
            if self.end <= self.start:
                raise ValueError(
                    f"End time ({format_timestamp(self.end)}) must be greater than "
                    f"start time ({format_timestamp(self.start)})"
                )

    @property
    def duration(self) -> float | None:
        return None if self.end is None else self.end - self.start

    def to_ytdlp_section(self) -> str:
        """Format as a yt-dlp --download-sections argument (e.g. '*42.0-55.0')."""
        end_part = "inf" if self.end is None else f"{self.end:g}"
        return f"*{self.start:g}-{end_part}"

    def to_filename_tag(self) -> str:
        """Format as a filesystem-safe range tag (e.g. '00m42s-00m55s')."""
        start_tag = _format_filename_time(self.start)
        end_tag = "end" if self.end is None else _format_filename_time(self.end)
        return f"{start_tag}-{end_tag}"


def parse_timestamp(raw: str) -> float:
    """Parse SS, MM:SS, or HH:MM:SS (with optional decimals) into seconds."""
    text = raw.strip()
    if not text:
        raise ValueError("Timestamp cannot be empty")

    match = _TIME_RE.match(text)
    if not match:
        raise ValueError(
            f"Invalid timestamp '{raw}'. Expected SS, MM:SS, or HH:MM:SS (e.g. 42, 0:42, 1:02:03.5)."
        )

    g1, g2, g3 = match.groups()
    seconds = float(g3)

    if g1 is not None and g2 is not None:
        hours = int(g1)
        minutes = int(g2)
        if minutes >= 60 or seconds >= 60:
            raise ValueError(f"Invalid timestamp '{raw}': minutes and seconds must be < 60.")
        return hours * 3600 + minutes * 60 + seconds

    if g1 is not None:
        minutes = int(g1)
        if seconds >= 60:
            raise ValueError(f"Invalid timestamp '{raw}': seconds must be < 60.")
        return minutes * 60 + seconds

    return seconds


def parse_range(raw: str) -> TimeRange:
    """Parse a time range string into a TimeRange.

    Supported formats:
      - START-END  (e.g. 0:42-0:55, 10-25.5)
      - START+DUR  (e.g. 0:42+10 -> 0:42 to 0:52)
      - -END       (e.g. -0:15 -> 0:00 to 0:15)
      - START-     (e.g. 0:42- -> 0:42 to end)
    """
    text = raw.strip()
    if not text:
        raise ValueError("Time range cannot be empty")

    if "+" in text:
        parts = text.split("+")
        if len(parts) != 2 or not parts[0].strip() or not parts[1].strip():
            raise ValueError(f"Invalid duration range '{raw}'. Expected START+DURATION (e.g. 0:42+10).")
        start = parse_timestamp(parts[0])
        duration = parse_timestamp(parts[1])
        if duration <= 0:
            raise ValueError(f"Duration must be > 0 in '{raw}'.")
        return TimeRange(start=start, end=start + duration)

    if "-" not in text:
        raise ValueError(
            f"Invalid range '{raw}'. Use START-END (e.g. 0:42-0:55) or START+DUR (e.g. 0:42+10)."
        )

    parts = text.split("-")
    if len(parts) != 2:
        raise ValueError(f"Invalid range '{raw}'. Expected a single '-' separator.")

    left, right = parts[0].strip(), parts[1].strip()
    if not left and not right:
        raise ValueError(f"Invalid range '{raw}'. Specify at least a start or end time.")

    start = 0.0 if not left else parse_timestamp(left)
    end = None if not right else parse_timestamp(right)
    return TimeRange(start=start, end=end)


def format_timestamp(seconds: float) -> str:
    """Format seconds as MM:SS or HH:MM:SS (with decimals only if non-integer)."""
    total_ms = round(seconds * 1000)
    ms = total_ms % 1000
    total_sec = total_ms // 1000
    hrs, rem = divmod(total_sec, 3600)
    mins, secs = divmod(rem, 60)

    frac = f".{ms:03d}".rstrip("0") if ms else ""
    if hrs:
        return f"{hrs}:{mins:02d}:{secs:02d}{frac}"
    return f"{mins}:{secs:02d}{frac}"


def _format_filename_time(seconds: float) -> str:
    total_ms = round(seconds * 1000)
    ms = total_ms % 1000
    total_sec = total_ms // 1000
    hrs, rem = divmod(total_sec, 3600)
    mins, secs = divmod(rem, 60)

    frac = f"_{ms:03d}".rstrip("0") if ms else ""
    if hrs:
        return f"{hrs:02d}h{mins:02d}m{secs:02d}s{frac}"
    return f"{mins:02d}m{secs:02d}s{frac}"
