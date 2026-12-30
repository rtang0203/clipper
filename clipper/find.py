"""The `clip find` command: search for footage, suggest shots, and save the ones you pick."""

from __future__ import annotations

import argparse
import re
import sys
import tempfile
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from clipper import cli
from clipper.board import save_board
from clipper.download import DownloadError, download_preview, slugify
from clipper.judge import JudgeError, RankedShot, pick_shots, rank_results
from clipper.media import MediaError, probe_media, require_ffmpeg
from clipper.pexels import search_pexels
from clipper.scenes import Shot, detect_cuts, extract_frame, split_shots
from clipper.search import SearchResult, search_youtube
from clipper.timestamps import TimeRange, format_timestamp, parse_range

# Every shortlisted video is previewed in full, so very long ones would take minutes each.
MAX_VIDEO_SECONDS = 20 * 60
# Caps the Gemini cost of a search, shared between the shortlisted videos.
MAX_FRAMES = 90
_PREVIEW_WORKERS = 5


def _positive_int(raw: str) -> int:
    value = int(raw)
    if value <= 0:
        raise argparse.ArgumentTypeError("must be at least 1")
    return value


def _clip_length(raw: str) -> tuple[float, float]:
    try:
        parsed = parse_range(raw)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc
    if parsed.end is None or parsed.start < 1:
        raise argparse.ArgumentTypeError("expected MIN-MAX seconds with a minimum of at least 1, e.g. 3-8")
    return parsed.start, parsed.end


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="clip find",
        description="Search YouTube or Pexels for footage, get a list of suggested shots, and save the ones you pick.",
        epilog=(
            "Examples:\n"
            '  clip find "high fashion runway"\n'
            '  clip find "high fashion runway" --count 10 --duration 2-5\n'
            '  clip find "high fashion runway" --dry-run\n'
            '  clip find "silk fabric" --source pexels'
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("query", nargs="+", help="What to search for.")
    parser.add_argument(
        "--source",
        choices=["youtube", "pexels"],
        default="youtube",
        help="Where to search: youtube (default), or pexels for free stock footage.",
    )
    parser.add_argument("--count", type=_positive_int, default=5, help="Most shots to suggest (default: 5).")
    parser.add_argument(
        "--duration",
        type=_clip_length,
        default=(3.0, 8.0),
        metavar="MIN-MAX",
        help="Clip length in seconds (default: 3-8).",
    )
    parser.add_argument("-o", "--out", type=Path, default=Path("clips"), help="Output directory (default: ./clips).")
    parser.add_argument(
        "--limit",
        type=_positive_int,
        default=20,
        help="Number of videos to search for (default: 20, at most 80 from Pexels). Live streams are left out.",
    )
    parser.add_argument(
        "--top",
        type=_positive_int,
        default=5,
        help="Most videos to look through for shots (default: 5).",
    )
    listing = parser.add_mutually_exclusive_group()
    listing.add_argument(
        "--dry-run",
        action="store_true",
        help="Stop after choosing videos: list them without looking for shots.",
    )
    listing.add_argument(
        "--no-rank",
        action="store_true",
        help="List every search result in its original order without calling Gemini.",
    )
    parser.add_argument(
        "--cookies",
        default=None,
        help="Browser name for yt-dlp --cookies-from-browser (e.g. chrome, safari, firefox).",
    )
    return parser


def _format_result(index: int, result: SearchResult, reason: str | None = None) -> str:
    details = [format_timestamp(result.duration)]
    if result.channel:
        details.append(result.channel)
    if result.view_count is not None:
        details.append(f"{result.view_count:,} views")
    if result.resolution:
        details.append(result.resolution)
    lines = [f"{index:>2}. {result.title}", f"    {' | '.join(details)}", f"    {result.url}"]
    if reason:
        lines.append(f"    {reason}")
    return "\n".join(lines)


def _format_range(time_range: TimeRange) -> str:
    assert time_range.end is not None
    return f"{format_timestamp(time_range.start)}-{format_timestamp(time_range.end)}"


def _format_shot(index: int, pick: RankedShot) -> str:
    result, time_range = pick.shot.result, pick.shot.time_range
    details = [f"{_format_range(time_range)} ({time_range.duration:.1f}s)", result.title]
    if result.resolution:
        details.append(result.resolution)
    # Only YouTube links can open at a given moment.
    moment = f"&t={int(time_range.start)}s" if "youtube.com/" in result.url else ""
    return f"{index:>2}. {pick.reason}\n    {' | '.join(details)}\n    {result.url}{moment}"


def _share_frames(available: Sequence[int], budget: int) -> list[int]:
    """Split `budget` frames between videos, passing on what short videos don't need."""
    shares = [0] * len(available)
    by_size = sorted(range(len(available)), key=lambda i: available[i])
    for position, i in enumerate(by_size):
        shares[i] = min(available[i], budget // (len(available) - position))
        budget -= shares[i]
    return shares


def _spread(ranges: Sequence[TimeRange], count: int) -> list[TimeRange]:
    """Return `count` ranges spaced evenly through `ranges`."""
    return [ranges[int((i + 0.5) * len(ranges) / count)] for i in range(count)]


def find_shots(
    results: Sequence[SearchResult],
    *,
    length: tuple[float, float],
    cookies_from_browser: str | None = None,
) -> list[Shot]:
    """Preview each video and return sampled shots, skipping videos that can't be previewed."""

    def preview(job: tuple[SearchResult, Path]) -> tuple[Path, list[TimeRange]] | None:
        result, work_dir = job
        try:
            path = download_preview(result.preview_url or result.url, work_dir, cookies_from_browser=cookies_from_browser)
            duration = probe_media(path).duration or result.duration
            return path, split_shots(detect_cuts(path), duration, length=length)
        except (DownloadError, MediaError) as exc:
            print(f"Skipped {result.title}: {exc}", file=sys.stderr)
            return None

    with (
        tempfile.TemporaryDirectory(prefix="clipper_") as tmp_name,
        ThreadPoolExecutor(max_workers=_PREVIEW_WORKERS) as pool,
    ):
        jobs = [(result, Path(tmp_name) / str(i)) for i, result in enumerate(results)]
        previews = [
            (result, *found) for result, found in zip(results, pool.map(preview, jobs), strict=True) if found
        ]
        shares = _share_frames([len(ranges) for _, _, ranges in previews], MAX_FRAMES)
        sampled = [
            (result, path, time_range)
            for (result, path, ranges), share in zip(previews, shares, strict=True)
            for time_range in _spread(ranges, share)
        ]

        def extract(item: tuple[SearchResult, Path, TimeRange]) -> Shot:
            result, path, time_range = item
            assert time_range.end is not None
            return Shot(result, time_range, extract_frame(path, (time_range.start + time_range.end) / 2))

        return list(pool.map(extract, sampled))


def parse_choice(raw: str, total: int) -> list[int]:
    """Parse '1,3', '1 3' or 'all' into list positions starting at 0."""
    text = raw.strip().lower()
    if text == "all":
        return list(range(total))
    numbers = [part for part in re.split(r"[,\s]+", text) if part]
    if not all(part.isdecimal() and 1 <= int(part) <= total for part in numbers):
        raise ValueError(f"Enter numbers from 1 to {total}, or all.")
    return list(dict.fromkeys(int(part) - 1 for part in numbers))


def _ask_choice(total: int) -> list[int]:
    while True:
        try:
            return parse_choice(input("\nWhich ones should I save? (e.g. 1,3 or all, Enter for none) "), total)
        except ValueError as exc:
            print(exc, file=sys.stderr)
        except (EOFError, KeyboardInterrupt):
            print()
            return []


def _save_shots(shots: Sequence[Shot], out_dir: Path, cookies: str | None) -> int:
    if shots:
        print("Saving at full quality...", file=sys.stderr)
    ranges_by_url: dict[str, list[TimeRange]] = {}
    for shot in shots:
        ranges_by_url.setdefault(shot.result.url, []).append(shot.time_range)

    exit_code = 0
    for url, ranges in ranges_by_url.items():
        request = cli.ClipRequest(
            source=url,
            ranges=tuple(ranges),
            out_dir=out_dir,
            name=None,
            cookies=cookies,
            fps=None,
            raw=False,
            audio_only=False,
            overwrite=False,
        )
        try:
            saved = cli.run(request)
        except (ValueError, OSError, DownloadError, MediaError) as exc:
            print(f"Error: could not save from {url}: {exc}", file=sys.stderr)
            exit_code = 1
            continue
        for path in saved:
            print(cli.format_clip_summary(path), flush=True)
    return exit_code


def main(argv: Sequence[str]) -> int:
    parser = build_parser()
    ns = parser.parse_args(argv)
    query = " ".join(ns.query).strip()
    if not query:
        parser.error("query cannot be empty")

    try:
        return _find(query, ns)
    except (OSError, DownloadError, MediaError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
    except JudgeError as exc:
        print(f"Error: {exc}\nUse --no-rank to list the search results without Gemini.", file=sys.stderr)
    return 1


def _find(query: str, ns: argparse.Namespace) -> int:
    if ns.source == "pexels":
        results = search_pexels(query, limit=ns.limit)
    else:
        results = search_youtube(query, limit=ns.limit, cookies_from_browser=ns.cookies)
    if not results:
        print(f"No videos found for '{query}'.", file=sys.stderr)
        return 1

    if ns.no_rank:
        for index, result in enumerate(results, start=1):
            print(_format_result(index, result))
        return 0

    require_ffmpeg()
    candidates = [result for result in results if result.duration <= MAX_VIDEO_SECONDS]
    if len(candidates) < len(results):
        skipped = len(results) - len(candidates)
        print(f"Left out {skipped} of {len(results)} videos for being over 20 minutes.", file=sys.stderr)
    ranked = rank_results(query, candidates, top=ns.top) if candidates else []
    if not ranked:
        print(
            f"None of the {len(candidates)} videos under 20 minutes looked like a good match. "
            "Try different words, such as adding 'footage', or use --no-rank to see every result.",
            file=sys.stderr,
        )
        return 1

    if ns.dry_run:
        for index, pick in enumerate(ranked, start=1):
            print(_format_result(index, pick.result, pick.reason))
        return 0

    print(f"Looking for shots in {len(ranked)} videos. This can take up to a minute.", file=sys.stderr)
    shots = find_shots([pick.result for pick in ranked], length=ns.duration, cookies_from_browser=ns.cookies)
    picks = pick_shots(query, shots, count=ns.count) if shots else []
    if not picks:
        print("No good shots found. Try a different search, or a wider --duration.", file=sys.stderr)
        return 1
    for index, pick in enumerate(picks, start=1):
        print(_format_shot(index, pick))
    board = ns.out / f"{slugify(query)}_board.jpg"
    save_board([pick.shot.frame for pick in picks], board)
    print(f"\nPictures of these clips: {board}")

    if not sys.stdin.isatty():
        return 0
    chosen = [picks[i].shot for i in _ask_choice(len(picks))]
    return _save_shots(chosen, ns.out, ns.cookies)
