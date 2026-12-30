"""Tests for `clip find`: search parsing, Gemini picks, shot splitting and saving."""

from __future__ import annotations

import io
import subprocess
import urllib.error
import urllib.request
from email.message import Message
from pathlib import Path
from typing import Any

import pytest

from clipper import cli, find, judge, search
from clipper.download import DownloadError
from clipper.media import probe_media, require_ffmpeg
from clipper.scenes import detect_cuts, split_shots
from clipper.timestamps import TimeRange


def _entry(video_id: str, **overrides: Any) -> dict[str, Any]:
    return {
        "url": f"https://www.youtube.com/watch?v={video_id}",
        "title": f"Video {video_id}",
        "channel": "Some Channel",
        "duration": 753,
        "view_count": 1514206,
        "description": None,
        **overrides,
    }


def _stub_search(monkeypatch: pytest.MonkeyPatch, entries: list[dict[str, Any]]) -> list[str]:
    targets: list[str] = []

    def fake_run(target: str, *args: str, cookies_from_browser: str | None = None) -> dict[str, Any]:
        targets.append(target)
        return {"entries": entries}

    monkeypatch.setattr(search, "run_ytdlp_json", fake_run)
    return targets


def test_find_lists_videos_and_skips_live_streams(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    targets = _stub_search(
        monkeypatch,
        [_entry("live", duration=None), _entry("a"), _entry("b", channel=None, view_count=None)],
    )
    assert cli.main(["find", "fashion", "runway", "--limit", "3", "--no-rank"]) == 0
    assert targets == ["ytsearch3:fashion runway"]
    assert capsys.readouterr().out.splitlines() == [
        " 1. Video a",
        "    12:33 | Some Channel | 1,514,206 views",
        "    https://www.youtube.com/watch?v=a",
        " 2. Video b",
        "    12:33",
        "    https://www.youtube.com/watch?v=b",
    ]


def test_find_reports_no_results(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    _stub_search(monkeypatch, [])
    assert cli.main(["find", "zxqv"]) == 1
    assert "No videos found for 'zxqv'" in capsys.readouterr().err


def test_find_reports_search_failure(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    def fail(*args: str, cookies_from_browser: str | None = None) -> dict[str, Any]:
        raise DownloadError("network down")

    monkeypatch.setattr(search, "run_ytdlp_json", fail)
    assert cli.main(["find", "runway"]) == 1
    assert capsys.readouterr().err == "Error: network down\n"


def _stub_picks(monkeypatch: pytest.MonkeyPatch, picks: list[dict[str, Any]]) -> None:
    monkeypatch.setattr(judge, "generate_json", lambda parts, schema: {"picks": picks})


def test_find_ranks_and_ignores_repeated_or_unknown_picks(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _stub_search(monkeypatch, [_entry("a"), _entry("b"), _entry("c")])
    picks = [(2, "best"), (9, "invented"), (-1, "invented"), (2, "repeat"), (0, "second"), (1, "over the cap")]
    _stub_picks(monkeypatch, [{"index": index, "reason": reason} for index, reason in picks])

    assert cli.main(["find", "runway", "--top", "2", "--dry-run"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert [line.strip() for line in lines if "views" not in line] == [
        "1. Video c",
        "https://www.youtube.com/watch?v=c",
        "best",
        "2. Video a",
        "https://www.youtube.com/watch?v=a",
        "second",
    ]


def test_find_reports_when_nothing_fits(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    _stub_search(monkeypatch, [_entry("a")])
    _stub_picks(monkeypatch, [])
    assert cli.main(["find", "runway"]) == 1
    assert "None of the 1 videos under 20 minutes" in capsys.readouterr().err


def test_find_reports_missing_api_key(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    _stub_search(monkeypatch, [_entry("a")])
    monkeypatch.setattr(judge, "load_dotenv", lambda path: False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    assert cli.main(["find", "runway"]) == 1
    err = capsys.readouterr().err
    assert "GEMINI_API_KEY is not set" in err
    assert "--no-rank" in err


@pytest.mark.parametrize(
    ("response", "expected"),
    [
        (
            urllib.error.HTTPError("u", 429, "Too Many", Message(), io.BytesIO(b'{"error": {"message": "slow down"}}')),
            "(429): slow down",
        ),
        (urllib.error.HTTPError("u", 502, "Bad Gateway", Message(), io.BytesIO(b"<html>")), "(502): Bad Gateway"),
        (TimeoutError("timed out"), "Could not reach Gemini: timed out"),
        (io.BytesIO(b'{"promptFeedback": {"blockReason": "SAFETY"}}'), "no usable answer"),
    ],
)
def test_find_reports_gemini_failures(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    response: Exception | io.BytesIO,
    expected: str,
) -> None:
    def fake_urlopen(request: urllib.request.Request, timeout: float) -> io.BytesIO:
        if isinstance(response, Exception):
            raise response
        return response

    _stub_search(monkeypatch, [_entry("a")])
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    assert cli.main(["find", "runway"]) == 1
    assert expected in capsys.readouterr().err


@pytest.fixture(scope="module")
def three_shot_video(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A 12s video that is red for 4s, green for 2s, then blue for 6s."""
    ffmpeg, _ = require_ffmpeg()
    out = tmp_path_factory.mktemp("shots") / "shots.mp4"
    colors = [("red", 4), ("lime", 2), ("blue", 6)]
    inputs = [arg for c, d in colors for arg in ("-f", "lavfi", "-i", f"color={c}:s=320x240:r=25:d={d}")]
    cmd = [ffmpeg, "-loglevel", "error", *inputs, "-filter_complex", "concat=n=3", "-pix_fmt", "yuv420p", str(out)]
    subprocess.run(cmd, check=True)
    return out


def test_detect_cuts(three_shot_video: Path) -> None:
    assert detect_cuts(three_shot_video) == pytest.approx([4.0, 6.0], abs=0.05)


def test_split_shots_respects_cuts_and_length() -> None:
    # 0-4 fits, 4-6 is too short, 6-36 is long enough for three parts.
    assert split_shots([4.0, 6.0], 36.0, length=(3, 8)) == [
        TimeRange(0.1, 3.9),
        TimeRange(7.1, 15.1),
        TimeRange(17.0, 25.0),
        TimeRange(26.9, 34.9),
    ]


def _stub_pipeline(monkeypatch: pytest.MonkeyPatch, source: Path, picks: list[int]) -> None:
    """Search returns one good video and one that can't be previewed; downloads serve `source`."""
    _stub_search(monkeypatch, [_entry("a", duration=12), _entry("broken", duration=12), _entry("long", duration=5000)])

    def fake_generate(parts: list[str | bytes], schema: dict[str, Any]) -> dict[str, Any]:
        chosen = picks if any(isinstance(part, bytes) for part in parts) else [0, 1]
        return {"picks": [{"index": index, "reason": f"pick {index}"} for index in chosen]}

    def fake_preview(url: str, work_dir: Path, *, cookies_from_browser: str | None = None) -> Path:
        if url.endswith("broken"):
            raise DownloadError("403")
        return source

    monkeypatch.setattr(judge, "generate_json", fake_generate)
    monkeypatch.setattr(find, "download_preview", fake_preview)
    monkeypatch.setattr(
        cli,
        "fetch_metadata",
        lambda url, **kwargs: cli.SourceMetadata(video_id="a", title="Shots", extractor="Youtube", duration=12),
    )
    monkeypatch.setattr(cli, "download_video", lambda url, work_dir, **kwargs: source)


def test_find_saves_only_chosen_shots(
    three_shot_video: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _stub_pipeline(monkeypatch, three_shot_video, picks=[1, 0])
    monkeypatch.setattr("sys.stdin.isatty", lambda: True, raising=False)
    answers = iter(["7", "1"])
    monkeypatch.setattr("builtins.input", lambda prompt: next(answers))

    assert cli.main(["find", "colors", "-o", str(tmp_path)]) == 0
    captured = capsys.readouterr()
    assert "Skipped Video broken: 403" in captured.err
    assert "Left out 1 of 3 videos" in captured.err
    assert "Enter numbers from 1 to 2, or all." in captured.err
    assert "&t=6s" in captured.out

    saved = list(tmp_path.glob("*.mp4"))
    assert [path.name for path in saved] == ["shots_a_00m06s_1-00m11s_9.mp4"]
    assert probe_media(saved[0]).duration == pytest.approx(5.8, abs=0.1)


def test_find_only_lists_and_pictures_shots_when_not_interactive(
    three_shot_video: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _stub_pipeline(monkeypatch, three_shot_video, picks=[0])
    monkeypatch.setattr("sys.stdin.isatty", lambda: False, raising=False)
    assert cli.main(["find", "colors", "-o", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    board = tmp_path / "colors_board.jpg"
    assert "1. pick 0" in out
    assert str(board) in out
    assert list(tmp_path.iterdir()) == [board]


@pytest.mark.parametrize(
    ("raw", "expected"), [("", []), ("all", [0, 1, 2]), ("3, 1", [2, 0]), ("1 2,2", [0, 1])]
)
def test_parse_choice(raw: str, expected: list[int]) -> None:
    assert find.parse_choice(raw, 3) == expected


@pytest.mark.parametrize("raw", ["0", "4", "x", "1-2"])
def test_parse_choice_invalid(raw: str) -> None:
    with pytest.raises(ValueError):
        find.parse_choice(raw, 3)


def test_share_frames_gives_unused_frames_to_longer_videos() -> None:
    assert find._share_frames([2, 100, 100], 30) == [2, 14, 14]
    assert find._share_frames([1] * 5, 3) == [0, 0, 1, 1, 1]


@pytest.mark.parametrize(
    "args",
    [
        [],
        [" "],
        ["runway", "--limit", "0"],
        ["runway", "--limit", "x"],
        ["runway", "--duration", "8-3"],
        ["runway", "--duration", "0-3"],
        ["runway", "--duration", "3-"],
        ["runway", "--dry-run", "--no-rank"],
        ["runway", "--source", "vimeo"],
    ],
)
def test_find_rejects_bad_arguments(args: list[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        cli.main(["find", *args])
    assert exc.value.code == 2
