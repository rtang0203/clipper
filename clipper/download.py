"""yt-dlp integration for metadata lookup and clip downloading."""

from __future__ import annotations

import json
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from clipper.timestamps import TimeRange

# Videos at or under this duration are downloaded once and trimmed locally,
# avoiding repeated requests (especially important for Instagram/TikTok rate limits).
SHORT_VIDEO_THRESHOLD_SECONDS = 120.0


class DownloadError(RuntimeError):
    """Raised when yt-dlp fails to inspect or download media."""


@dataclass(frozen=True)
class SourceMetadata:
    """Basic metadata returned by yt-dlp for a URL."""

    video_id: str
    title: str
    extractor: str
    duration: float | None


def _base_ytdlp_cmd(cookies_from_browser: str | None) -> list[str]:
    cmd = [
        sys.executable,
        "-m",
        "yt_dlp",
        "--no-playlist",
        "--no-warnings",
    ]
    if cookies_from_browser:
        cmd.extend(["--cookies-from-browser", cookies_from_browser])
    return cmd


def _format_ytdlp_error(stderr: str, url: str, cookies_from_browser: str | None) -> str:
    msg = stderr.strip() or "yt-dlp exited with an unknown error"
    lower = msg.lower()
    if not cookies_from_browser and (
        "login" in lower
        or "sign in" in lower
        or "cookies" in lower
        or "instagram" in url.lower()
        or "rate-limit" in lower
    ):
        msg += "\nHint: try passing --cookies chrome (or safari/firefox) for login-gated or rate-limited posts."
    return msg


def fetch_metadata(url: str, *, cookies_from_browser: str | None = None) -> SourceMetadata:
    """Fetch video metadata without downloading the media."""
    cmd = [
        *_base_ytdlp_cmd(cookies_from_browser),
        "--dump-single-json",
        "--skip-download",
        url,
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise DownloadError(_format_ytdlp_error(proc.stderr, url, cookies_from_browser))

    try:
        data = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        raise DownloadError(f"Could not parse yt-dlp metadata output: {exc}") from exc

    duration_raw = data.get("duration")
    duration = float(duration_raw) if isinstance(duration_raw, (int, float)) else None

    return SourceMetadata(
        video_id=str(data.get("id") or "video"),
        title=str(data.get("title") or "clip"),
        extractor=str(data.get("extractor_key") or data.get("extractor") or "unknown"),
        duration=duration,
    )


def download_video(
    url: str,
    work_dir: Path,
    *,
    time_range: TimeRange | None = None,
    cookies_from_browser: str | None = None,
    raw: bool = False,
    audio_only: bool = False,
) -> Path:
    """Download a video (or a single time range) into `work_dir` and return the file path."""
    work_dir.mkdir(parents=True, exist_ok=True)
    stem = f"source_{time_range.to_filename_tag()}" if time_range else "source_full"
    output_template = str(work_dir / f"{stem}.%(ext)s")

    cmd = [
        *_base_ytdlp_cmd(cookies_from_browser),
        "-f",
        "ba/b" if audio_only else "bv*+ba/b",
        "-S",
        "res,vcodec:h264,acodec:aac",
        "-o",
        output_template,
        "--print",
        "after_move:filepath",
    ]
    if time_range is not None:
        cmd.extend(["--download-sections", time_range.to_ytdlp_section()])
        if not raw:
            cmd.append("--force-keyframes-at-cuts")

    cmd.append(url)
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise DownloadError(_format_ytdlp_error(proc.stderr, url, cookies_from_browser))

    lines = [line.strip() for line in proc.stdout.splitlines() if line.strip()]
    for line in reversed(lines):
        candidate = Path(line)
        if candidate.is_file():
            return candidate

    matches = sorted(work_dir.glob(f"{stem}.*"))
    if matches:
        return matches[-1]
    raise DownloadError(f"yt-dlp succeeded but no output file was found in {work_dir}")


def slugify(text: str, *, max_length: int = 48) -> str:
    """Convert a video title into a clean, shell-safe filename prefix."""
    ascii_only = text.encode("ascii", "ignore").decode("ascii").lower()
    cleaned = re.sub(r"[^a-z0-9]+", "-", ascii_only).strip("-")
    if not cleaned:
        return "clip"
    return cleaned[:max_length].rstrip("-") or "clip"
