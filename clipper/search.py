"""Keyword search for candidate videos (metadata only, nothing is downloaded)."""

from __future__ import annotations

from dataclasses import dataclass

from clipper.download import run_ytdlp_json


@dataclass(frozen=True)
class SearchResult:
    """One candidate video. `description` is the short snippet YouTube shows in search results.

    `resolution` and `preview_url` (a small copy of the video) are only known for stock footage.
    """

    url: str
    title: str
    channel: str | None
    duration: float
    view_count: int | None
    description: str
    resolution: str | None = None
    preview_url: str | None = None


def search_youtube(query: str, *, limit: int, cookies_from_browser: str | None = None) -> list[SearchResult]:
    """Return up to `limit` YouTube videos matching `query`, in YouTube's relevance order."""
    data = run_ytdlp_json(
        f"ytsearch{limit}:{query}",
        "--flat-playlist",
        cookies_from_browser=cookies_from_browser,
    )
    return [
        SearchResult(
            url=entry["url"],
            title=entry["title"],
            channel=entry.get("channel"),
            duration=float(entry["duration"]),
            view_count=entry.get("view_count"),
            description=entry.get("description") or "",
        )
        for entry in data["entries"]
        # Live and upcoming streams have no duration and can't be clipped.
        if entry.get("duration")
    ]
