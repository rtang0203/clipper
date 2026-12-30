"""Command-line interface for clipper."""

from __future__ import annotations

import argparse
import re
import sys
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from clipper import __version__
from clipper.download import (
    SHORT_VIDEO_THRESHOLD_SECONDS,
    DownloadError,
    SourceMetadata,
    download_video,
    fetch_metadata,
    slugify,
)
from clipper.media import MediaError, probe_media, process_clip, require_ffmpeg
from clipper.pexels import append_credit, fetch_stock_video, is_pexels_page
from clipper.timestamps import TimeRange, format_timestamp, parse_range

# "-0:15" (start of video to 0:15) looks like an option flag to argparse.
_LEADING_DASH_RANGE_RE = re.compile(r"-\d[\d:.]*")


@dataclass(frozen=True)
class ClipRequest:
    """Validated user request for one CLI invocation."""

    source: str
    ranges: tuple[TimeRange, ...]
    out_dir: Path
    name: str | None
    cookies: str | None
    fps: float | None
    raw: bool
    audio_only: bool
    overwrite: bool


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="clip",
        description="Pull and normalize video clips from YouTube, TikTok, Instagram, X, Pexels, or local files.",
        epilog=(
            "Examples:\n"
            "  clip https://youtu.be/dQw4w9WgXcQ 0:42-0:55\n"
            "  clip https://youtu.be/dQw4w9WgXcQ 0:10-0:18 1:05+7\n"
            "  clip https://www.instagram.com/reel/... --cookies chrome\n"
            "  clip ./recording.mov 0:05-0:12 -o ./broll --name intro\n"
            '  clip find "high fashion runway"   (find footage; see clip find --help)'
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("source", help="Video URL or path to a local video file.")
    parser.add_argument(
        "ranges",
        nargs="*",
        help="Optional timestamp ranges (START-END, START+DUR, -END, START-). Omit for full clip.",
    )
    parser.add_argument(
        "-o",
        "--out",
        type=Path,
        default=Path("clips"),
        help="Output directory (default: ./clips).",
    )
    parser.add_argument(
        "--name",
        default=None,
        help="Custom output filename prefix.",
    )
    parser.add_argument(
        "--cookies",
        default=None,
        help="Browser name for yt-dlp --cookies-from-browser (e.g. chrome, safari, firefox).",
    )
    parser.add_argument(
        "--fps",
        type=float,
        default=None,
        help="Force a specific constant frame rate (e.g. 24, 30, 60).",
    )
    parser.add_argument(
        "--raw",
        action="store_true",
        help="Skip re-encoding; keep original codec/container. Cuts snap to keyframes, so clips can run several seconds long.",
    )
    parser.add_argument(
        "--audio-only",
        action="store_true",
        help="Extract 48kHz WAV audio instead of video.",
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="Overwrite existing output files instead of appending a numeric suffix.",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
    )
    return parser


def parse_args(argv: Sequence[str]) -> ClipRequest:
    parser = build_parser()
    ns = parser.parse_args([f"0{arg}" if _LEADING_DASH_RANGE_RE.fullmatch(arg) else arg for arg in argv])

    if ns.fps is not None and ns.fps <= 0:
        parser.error("--fps must be a positive number.")
    if ns.raw and ns.audio_only:
        parser.error("--raw and --audio-only cannot be used together.")
    if ns.raw and ns.fps is not None:
        parser.error("--fps cannot be used with --raw (changing frame rate requires re-encoding).")

    parsed_ranges: list[TimeRange] = []
    for raw_range in ns.ranges:
        try:
            parsed_ranges.append(parse_range(raw_range))
        except ValueError as exc:
            parser.error(str(exc))

    return ClipRequest(
        source=ns.source,
        ranges=tuple(parsed_ranges),
        out_dir=ns.out,
        name=ns.name,
        cookies=ns.cookies,
        fps=ns.fps,
        raw=ns.raw,
        audio_only=ns.audio_only,
        overwrite=ns.overwrite,
    )


def resolve_output_path(
    out_dir: Path,
    *,
    base_stem: str,
    time_range: TimeRange | None,
    extension: str,
    custom_name: str | None = None,
    index: int | None = None,
    total_clips: int = 1,
    overwrite: bool = False,
) -> Path:
    """Build a collision-safe output path inside `out_dir`."""
    ext = extension if extension.startswith(".") else f".{extension}"

    if custom_name:
        prefix = slugify(custom_name)
        stem = f"{prefix}_{index:02d}" if total_clips > 1 and index is not None else prefix
    elif time_range is not None:
        stem = f"{base_stem}_{time_range.to_filename_tag()}"
    else:
        stem = base_stem

    candidate = out_dir / f"{stem}{ext}"
    if overwrite or not candidate.exists():
        return candidate

    counter = 2
    while True:
        numbered = out_dir / f"{stem}_{counter}{ext}"
        if not numbered.exists():
            return numbered
        counter += 1


def _validate_ranges_against_duration(ranges: Sequence[TimeRange], duration: float | None) -> None:
    if duration is None:
        return
    for r in ranges:
        if r.start >= duration:
            raise ValueError(
                f"Range {r.to_filename_tag()} starts at {format_timestamp(r.start)}, "
                f"past the video duration ({format_timestamp(duration)})."
            )


def _output_extension(src: Path, *, raw: bool, audio_only: bool) -> str:
    if audio_only:
        return ".wav"
    if raw and src.suffix:
        return src.suffix
    return ".mp4"


def format_clip_summary(path: Path) -> str:
    size_mb = path.stat().st_size / (1024 * 1024)
    try:
        info = probe_media(path)
    except MediaError:
        return f"Saved: {path} ({size_mb:.2f} MB)"

    parts: list[str] = []
    if info.width and info.height:
        parts.append(f"{info.width}x{info.height}")
    if info.fps:
        parts.append(f"{info.fps:g}fps")
    if info.duration is not None:
        parts.append(f"{info.duration:.1f}s")
    parts.append(f"{size_mb:.2f} MB")
    return f"Saved: {path} ({', '.join(parts)})"


def _run_local(req: ClipRequest, local_path: Path) -> list[Path]:
    info = probe_media(local_path)
    _validate_ranges_against_duration(req.ranges, info.duration)

    base_stem = slugify(local_path.stem)
    ext = _output_extension(local_path, raw=req.raw, audio_only=req.audio_only)
    targets: Sequence[TimeRange | None] = req.ranges if req.ranges else (None,)
    saved: list[Path] = []

    for idx, time_range in enumerate(targets, start=1):
        dst = resolve_output_path(
            req.out_dir,
            base_stem=base_stem,
            time_range=time_range,
            extension=ext,
            custom_name=req.name,
            index=idx,
            total_clips=len(targets),
            overwrite=req.overwrite,
        )
        process_clip(
            local_path,
            dst,
            time_range=time_range,
            fps=req.fps,
            raw=req.raw,
            audio_only=req.audio_only,
        )
        saved.append(dst)
    return saved


def _run_remote(req: ClipRequest) -> list[Path]:
    stock = fetch_stock_video(req.source) if is_pexels_page(req.source) else None
    meta: SourceMetadata = stock.meta if stock else fetch_metadata(req.source, cookies_from_browser=req.cookies)
    media_url = stock.download_url if stock else req.source
    _validate_ranges_against_duration(req.ranges, meta.duration)

    base_stem = f"{slugify(meta.title)}_{meta.video_id}"
    targets: Sequence[TimeRange | None] = req.ranges if req.ranges else (None,)
    saved: list[Path] = []

    with tempfile.TemporaryDirectory(prefix="clipper_") as tmp_name:
        tmp_dir = Path(tmp_name)
        download_full_first = not req.ranges or (
            meta.duration is not None and meta.duration <= SHORT_VIDEO_THRESHOLD_SECONDS
        )
        cached_full: Path | None = None

        if download_full_first:
            cached_full = download_video(
                media_url,
                tmp_dir,
                time_range=None,
                cookies_from_browser=req.cookies,
                raw=req.raw,
                audio_only=req.audio_only,
            )

        for idx, time_range in enumerate(targets, start=1):
            local_range: TimeRange | None
            if cached_full is not None:
                src_file = cached_full
                local_range = time_range
            else:
                try:
                    src_file = download_video(
                        media_url,
                        tmp_dir,
                        time_range=time_range,
                        cookies_from_browser=req.cookies,
                        raw=req.raw,
                        audio_only=req.audio_only,
                    )
                    local_range = None
                except DownloadError as exc:
                    # Fall back to downloading the full video once and trimming locally.
                    print(
                        f"Could not download only that section ({exc}).\n"
                        "Downloading the whole video instead, which can take several minutes.",
                        file=sys.stderr,
                    )
                    cached_full = download_video(
                        media_url,
                        tmp_dir,
                        time_range=None,
                        cookies_from_browser=req.cookies,
                        raw=req.raw,
                        audio_only=req.audio_only,
                    )
                    src_file = cached_full
                    local_range = time_range

            ext = _output_extension(src_file, raw=req.raw, audio_only=req.audio_only)
            dst = resolve_output_path(
                req.out_dir,
                base_stem=base_stem,
                time_range=time_range,
                extension=ext,
                custom_name=req.name,
                index=idx,
                total_clips=len(targets),
                overwrite=req.overwrite,
            )
            process_clip(
                src_file,
                dst,
                time_range=local_range,
                fps=req.fps,
                raw=req.raw,
                audio_only=req.audio_only,
            )
            saved.append(dst)
            if stock:
                append_credit(stock, dst)

    return saved


def run(req: ClipRequest) -> list[Path]:
    """Execute a ClipRequest and return paths to all saved clips."""
    require_ffmpeg()
    local_candidate = Path(req.source).expanduser()
    if local_candidate.is_file():
        return _run_local(req, local_candidate)
    if "://" not in req.source:
        raise ValueError(f"Source '{req.source}' is neither an existing local file nor a URL.")
    return _run_remote(req)


def main(argv: Sequence[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if args and args[0] == "find":
        from clipper import find  # find imports this module to save clips

        return find.main(args[1:])

    req = parse_args(args)
    try:
        saved = run(req)
    except (ValueError, OSError, DownloadError, MediaError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    for path in saved:
        print(format_clip_summary(path))
    return 0
