"""Pexels stock footage: search, lookup by page link, and credits in SOURCES.md."""

from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

from clipper import ENV_FILE
from clipper.download import DownloadError, SourceMetadata
from clipper.search import SearchResult

_API_URL = "https://api.pexels.com/v1/videos"
_TIMEOUT_SECONDS = 30
_MAX_PER_PAGE = 80
_PAGE_RE = re.compile(r"://(?:www\.)?pexels\.com/(?:[\w-]+/)?video/(?:(?P<slug>[^/?#]+)-)?(?P<id>\d+)(?:[/?#]|$)")
# Edits are 1080x1920. A smaller video, or a landscape one below 4K, has to be enlarged to fill that.
_EDIT_WIDTH, _EDIT_HEIGHT = 1080, 1920
_PREVIEW_MIN_SIDE = 360

_CREDITS_HEADER = "| Clip | Source | Creator | Licence | Downloaded |\n|---|---|---|---|---|"


@dataclass(frozen=True)
class StockVideo:
    """A Pexels video ready to download, with the details its credit needs."""

    meta: SourceMetadata
    page_url: str
    creator: str
    download_url: str


def is_pexels_page(url: str) -> bool:
    return _PAGE_RE.search(url) is not None


def search_pexels(query: str, *, limit: int) -> list[SearchResult]:
    """Return up to `limit` videos matching `query`, with those that fill a 1080x1920 edit first."""
    # A request counts the same against the rate limit whatever its size, so ask for a full page to choose from.
    data = _get_json("search", query=query, size="medium", per_page=_MAX_PER_PAGE)
    found = [(video, files) for video in data["videos"] if (files := _mp4_files(video))]
    found.sort(key=lambda item: not _fills_edit(item[1][-1]))
    return [
        SearchResult(
            url=video["url"],
            title=_title(video["url"]),
            channel=video["user"]["name"],
            duration=float(video["duration"]),
            view_count=None,
            description="",
            resolution=f"{files[-1]['width']}x{files[-1]['height']}",
            preview_url=next((f for f in files if _short_side(f) >= _PREVIEW_MIN_SIDE), files[-1])["link"],
        )
        for video, files in found[:limit]
    ]


def fetch_stock_video(url: str) -> StockVideo:
    """Look up the video on a Pexels page."""
    match = _PAGE_RE.search(url)
    assert match is not None
    video = _get_json(f"videos/{match['id']}")
    files = _mp4_files(video)
    if not files:
        raise DownloadError(f"Pexels has no MP4 file for {url}")
    return StockVideo(
        meta=SourceMetadata(
            video_id=str(video["id"]),
            title=_title(video["url"]),
            extractor="Pexels",
            duration=float(video["duration"]),
        ),
        page_url=video["url"],
        creator=video["user"]["name"],
        download_url=files[-1]["link"],
    )


def append_credit(stock: StockVideo, clip: Path) -> None:
    """Add a row for `clip` to the SOURCES.md beside it."""
    sources = clip.parent / "SOURCES.md"
    text = sources.read_text(encoding="utf-8").rstrip() if sources.exists() else "# Clip sources"
    if not text.splitlines()[-1].startswith("|"):
        text += f"\n\n{_CREDITS_HEADER}"
    today = date.today()
    creator = stock.creator.replace("|", "\\|")
    row = (
        f"| `{clip.name}` | {stock.page_url} | {creator} | [Pexels](https://www.pexels.com/license/) "
        f"| {today.day} {today:%B %Y} |"
    )
    sources.write_text(f"{text}\n{row}\n", encoding="utf-8")


def _title(page_url: str) -> str:
    # The API gives no title, but most page links contain one.
    match = _PAGE_RE.search(page_url)
    slug = match["slug"] if match else None
    return slug.replace("-", " ").capitalize() if slug else "Pexels video"


def _short_side(file: dict[str, Any]) -> int:
    return min(file["width"], file["height"])


def _fills_edit(file: dict[str, Any]) -> bool:
    return file["width"] >= _EDIT_WIDTH and file["height"] >= _EDIT_HEIGHT


def _mp4_files(video: dict[str, Any]) -> list[dict[str, Any]]:
    """Return the video's MP4 files, smallest first. Streaming playlists have no size and are left out."""
    files = [f for f in video["video_files"] if f["file_type"] == "video/mp4" and f["width"] and f["height"]]
    return sorted(files, key=_short_side)


def _get_json(path: str, **params: str | int) -> dict[str, Any]:
    load_dotenv(ENV_FILE)
    api_key = os.environ.get("PEXELS_API_KEY")
    if not api_key:
        raise DownloadError(f"PEXELS_API_KEY is not set. Add it to {ENV_FILE}.")

    url = f"{_API_URL}/{path}"
    if params:
        url += f"?{urllib.parse.urlencode(params)}"
    # Pexels answers 403 to urllib's default User-Agent.
    request = urllib.request.Request(url, headers={"Authorization": api_key, "User-Agent": "clipper"})
    try:
        with urllib.request.urlopen(request, timeout=_TIMEOUT_SECONDS) as response:
            return json.load(response)
    except urllib.error.HTTPError as exc:
        raise DownloadError(f"Pexels request failed ({exc.code}): {exc.reason}") from exc
    except OSError as exc:
        raise DownloadError(f"Could not reach Pexels: {exc}") from exc
