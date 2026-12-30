"""Tests for Pexels stock footage and the numbered picture board."""

from __future__ import annotations

import io
import json
import subprocess
import urllib.error
import urllib.request
from email.message import Message
from pathlib import Path
from typing import Any

import pytest
from PIL import Image

from clipper import cli, find, judge, pexels
from clipper.board import save_board
from clipper.media import require_ffmpeg

SILK_PAGE = "https://www.pexels.com/video/silk-fabric-in-motion-111/"


def _file(width: int | None, height: int | None, file_type: str = "video/mp4") -> dict[str, Any]:
    return {"file_type": file_type, "width": width, "height": height, "link": f"https://files.test/{width}x{height}"}


def _video(video_id: int, page: str, *files: dict[str, Any], creator: str = "Ana Lee") -> dict[str, Any]:
    return {"id": video_id, "url": page, "duration": 12, "user": {"name": creator}, "video_files": list(files)}


SILK = _video(
    111, SILK_PAGE, _file(2160, 3840), _file(None, None, "application/x-mpegURL"), _file(360, 640), _file(240, 426)
)


def _stub_api(monkeypatch: pytest.MonkeyPatch, response: dict[str, Any] | Exception) -> list[urllib.request.Request]:
    requests: list[urllib.request.Request] = []

    def fake_urlopen(request: urllib.request.Request, timeout: float) -> io.BytesIO:
        requests.append(request)
        if isinstance(response, Exception):
            raise response
        return io.BytesIO(json.dumps(response).encode())

    monkeypatch.setenv("PEXELS_API_KEY", "test-key")
    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    return requests


def test_find_lists_pexels_videos_that_fill_the_frame_first(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    requests = _stub_api(
        monkeypatch,
        {
            "videos": [
                _video(1, "https://www.pexels.com/video/1/", _file(1920, 1080)),
                _video(2, "https://www.pexels.com/video/wide-silk-2/", _file(3840, 2160)),
                SILK,
                _video(4, "https://www.pexels.com/video/no-files-4/"),
            ]
        },
    )
    assert cli.main(["find", "silk fabric", "--source", "pexels", "--no-rank"]) == 0
    assert capsys.readouterr().out.splitlines() == [
        " 1. Wide silk",
        "    0:12 | Ana Lee | 3840x2160",
        "    https://www.pexels.com/video/wide-silk-2/",
        " 2. Silk fabric in motion",
        "    0:12 | Ana Lee | 2160x3840",
        f"    {SILK_PAGE}",
        " 3. Pexels video",
        "    0:12 | Ana Lee | 1920x1080",
        "    https://www.pexels.com/video/1/",
    ]
    (request,) = requests
    assert request.full_url == "https://api.pexels.com/v1/videos/search?query=silk+fabric&size=medium&per_page=80"
    assert request.get_header("Authorization") == "test-key"
    # urllib's own User-Agent is refused with a 403.
    assert request.get_header("User-agent") == "clipper"


def test_find_limits_pexels_results(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    _stub_api(monkeypatch, {"videos": [SILK, SILK, SILK]})
    assert cli.main(["find", "silk", "--source", "pexels", "--limit", "2", "--no-rank"]) == 0
    assert capsys.readouterr().out.count(SILK_PAGE) == 2


def test_find_reports_missing_pexels_key(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr(pexels, "load_dotenv", lambda path: False)
    monkeypatch.delenv("PEXELS_API_KEY", raising=False)
    assert cli.main(["find", "silk", "--source", "pexels"]) == 1
    assert "PEXELS_API_KEY is not set" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (urllib.error.HTTPError("u", 429, "Too Many Requests", Message(), None), "(429): Too Many Requests"),
        (TimeoutError("timed out"), "Could not reach Pexels: timed out"),
    ],
)
def test_find_reports_pexels_failures(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], error: Exception, expected: str
) -> None:
    _stub_api(monkeypatch, error)
    assert cli.main(["find", "silk", "--source", "pexels"]) == 1
    assert expected in capsys.readouterr().err


@pytest.fixture(scope="module")
def stock_video(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A 12s portrait video."""
    ffmpeg, _ = require_ffmpeg()
    out = tmp_path_factory.mktemp("stock") / "stock.mp4"
    source = ["-f", "lavfi", "-i", "testsrc=duration=12:size=180x320:rate=25"]
    subprocess.run([ffmpeg, "-loglevel", "error", *source, "-pix_fmt", "yuv420p", str(out)], check=True)
    return out


def test_find_saves_and_credits_stock_clips(
    stock_video: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    downloads: list[str] = []

    def fake_download(url: str, work_dir: Path, **kwargs: Any) -> Path:
        downloads.append(url)
        return stock_video

    requests = _stub_api(monkeypatch, {"videos": [SILK]})
    monkeypatch.setattr(judge, "generate_json", lambda parts, schema: {"picks": [{"index": 0, "reason": "silk"}]})
    monkeypatch.setattr(find, "download_preview", fake_download)
    monkeypatch.setattr(cli, "download_video", fake_download)
    monkeypatch.setattr("sys.stdin.isatty", lambda: True, raising=False)

    def choose(prompt: str) -> str:
        assert (tmp_path / "silk_board.jpg").exists()
        assert downloads == ["https://files.test/360x640"]
        _stub_api(monkeypatch, SILK)
        return "1"

    monkeypatch.setattr("builtins.input", choose)

    assert cli.main(["find", "silk", "--source", "pexels", "-o", str(tmp_path)]) == 0
    assert len(requests) == 1
    assert downloads == ["https://files.test/360x640", "https://files.test/2160x3840"]
    assert f"    {SILK_PAGE}\n" in capsys.readouterr().out
    (clip,) = tmp_path.glob("*.mp4")
    assert clip.name.startswith("silk-fabric-in-motion_111_")
    credit = (tmp_path / "SOURCES.md").read_text().splitlines()[-1]
    assert credit.startswith(f"| `{clip.name}` | {SILK_PAGE} | Ana Lee | [Pexels](https://www.pexels.com/license/) |")


def test_append_credit_adds_rows_and_keeps_existing_text(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _stub_api(monkeypatch, _video(5, SILK_PAGE, _file(1080, 1920), creator="A | B"))
    stock = pexels.fetch_stock_video(SILK_PAGE)
    for name in ("one.mp4", "two.mp4"):
        pexels.append_credit(stock, tmp_path / name)
    sources = tmp_path / "SOURCES.md"
    lines = sources.read_text().splitlines()
    assert lines[:3] == ["# Clip sources", "", "| Clip | Source | Creator | Licence | Downloaded |"]
    assert [line.split(" | ")[0] for line in lines[4:]] == ["| `one.mp4`", "| `two.mp4`"]
    assert "A \\| B" in lines[4]

    sources.write_text("My own notes.\n")
    pexels.append_credit(stock, tmp_path / "three.mp4")
    assert sources.read_text().startswith("My own notes.\n\n| Clip | Source |")


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        (SILK_PAGE, True),
        ("https://www.pexels.com/video/111/", True),
        ("https://www.pexels.com/es-es/video/seda-111/", True),
        ("https://www.pexels.com/video/111?x=1", True),
        ("https://www.pexels.com/photo/silk-111/", False),
        ("https://youtu.be/dQw4w9WgXcQ", False),
    ],
)
def test_is_pexels_page(url: str, expected: bool) -> None:
    assert pexels.is_pexels_page(url) is expected


def _jpeg(width: int, height: int) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (width, height), "red").save(buffer, "JPEG")
    return buffer.getvalue()


def test_save_board_wraps_rows_and_numbers_tiles(tmp_path: Path) -> None:
    path = tmp_path / "new" / "board.jpg"
    # 640px wide each once scaled to 360px high, so two fit in a row.
    save_board([_jpeg(320, 180)] * 3, path)
    with Image.open(path) as board:
        assert board.size == (12 + 2 * (640 + 12), 12 + 2 * (360 + 12))
        for left, top in [(12, 12), (664, 12), (12, 384)]:
            badge = board.crop((left, top, left + 50, top + 45)).convert("L")
            assert badge.getextrema() == pytest.approx((0, 255), abs=12)
