"""Unit and real-ffmpeg integration tests for clipper."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from clipper import cli, download
from clipper.download import DownloadError, SourceMetadata, download_video, slugify
from clipper.media import probe_media, require_ffmpeg
from clipper.timestamps import TimeRange


@pytest.fixture(scope="module")
def sample_video(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Create a real 6-second synthetic MP4 with video + 440Hz audio using ffmpeg."""
    ffmpeg, _ = require_ffmpeg()
    out = tmp_path_factory.mktemp("media") / "sample_source.mp4"
    cmd = [
        ffmpeg,
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-f",
        "lavfi",
        "-i",
        "testsrc=duration=6:size=320x240:rate=30",
        "-f",
        "lavfi",
        "-i",
        "sine=frequency=440:duration=6:sample_rate=44100",
        "-c:v",
        "libx264",
        "-g",
        "30",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-shortest",
        str(out),
    ]
    subprocess.run(cmd, check=True)
    return out


def test_slugify() -> None:
    assert slugify("High Fashion Runway 2026!! (4K)") == "high-fashion-runway-2026-4k"
    assert slugify("   🔥   ") == "clip"
    assert len(slugify("a" * 100, max_length=20)) == 20


def test_resolve_output_path_collision_and_overwrite(tmp_path: Path) -> None:
    first = cli.resolve_output_path(
        tmp_path,
        base_stem="demo_abc",
        time_range=TimeRange(1.0, 3.0),
        extension=".mp4",
    )
    assert first == tmp_path / "demo_abc_00m01s-00m03s.mp4"
    first.write_bytes(b"existing")

    second = cli.resolve_output_path(
        tmp_path,
        base_stem="demo_abc",
        time_range=TimeRange(1.0, 3.0),
        extension=".mp4",
    )
    assert second == tmp_path / "demo_abc_00m01s-00m03s_2.mp4"

    overwritten = cli.resolve_output_path(
        tmp_path,
        base_stem="demo_abc",
        time_range=TimeRange(1.0, 3.0),
        extension=".mp4",
        overwrite=True,
    )
    assert overwritten == first


def test_cli_local_trim_and_normalize(sample_video: Path, tmp_path: Path) -> None:
    out_dir = tmp_path / "out"
    code = cli.main([str(sample_video), "0:01-0:03", "-o", str(out_dir)])
    assert code == 0

    files = list(out_dir.glob("*.mp4"))
    assert len(files) == 1
    info = probe_media(files[0])
    assert info.video_codec == "h264"
    assert info.audio_codec == "aac"
    assert info.width == 320
    assert info.height == 240
    assert info.duration is not None and 1.8 <= info.duration <= 2.2


def test_cli_local_multiple_ranges_custom_name_and_fps(sample_video: Path, tmp_path: Path) -> None:
    out_dir = tmp_path / "out"
    code = cli.main(
        [
            str(sample_video),
            "0:01-0:02.5",
            "0:04+1.5",
            "-o",
            str(out_dir),
            "--name",
            "Runway Shot",
            "--fps",
            "24",
        ]
    )
    assert code == 0

    f1 = out_dir / "runway-shot_01.mp4"
    f2 = out_dir / "runway-shot_02.mp4"
    assert f1.is_file() and f2.is_file()

    info1 = probe_media(f1)
    assert info1.fps == pytest.approx(24.0, abs=0.5)
    assert info1.duration is not None and 1.3 <= info1.duration <= 1.7


def test_cli_local_audio_only(sample_video: Path, tmp_path: Path) -> None:
    out_dir = tmp_path / "out"
    code = cli.main([str(sample_video), "1-3", "-o", str(out_dir), "--audio-only"])
    assert code == 0

    wavs = list(out_dir.glob("*.wav"))
    assert len(wavs) == 1
    info = probe_media(wavs[0])
    assert info.video_codec is None
    assert info.audio_codec == "pcm_s16le"
    assert info.duration is not None and 1.8 <= info.duration <= 2.2


def test_cli_local_raw_mode(sample_video: Path, tmp_path: Path) -> None:
    out_dir = tmp_path / "out"
    code = cli.main([str(sample_video), "-o", str(out_dir), "--raw"])
    assert code == 0

    files = list(out_dir.glob("*.mp4"))
    assert len(files) == 1
    assert files[0].stat().st_size == sample_video.stat().st_size


def test_cli_local_raw_trim(sample_video: Path, tmp_path: Path) -> None:
    out_dir = tmp_path / "out"
    code = cli.main([str(sample_video), "0:01-0:04", "-o", str(out_dir), "--raw"])
    assert code == 0

    files = list(out_dir.glob("*.mp4"))
    assert len(files) == 1
    info = probe_media(files[0])
    assert info.video_codec == "h264"
    assert info.duration is not None and 2.5 <= info.duration <= 4.0


def test_cli_rejects_range_past_duration(
    sample_video: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code = cli.main([str(sample_video), "0:30-0:40", "-o", str(tmp_path)])
    assert code == 1
    assert "past the video duration" in capsys.readouterr().err


def test_cli_accepts_range_without_start(sample_video: Path, tmp_path: Path) -> None:
    code = cli.main([str(sample_video), "-0:02", "-o", str(tmp_path)])
    assert code == 0
    info = probe_media(tmp_path / "sample-source_00m00s-00m02s.mp4")
    assert info.duration is not None and 1.8 <= info.duration <= 2.2


def test_cli_reports_output_path_errors(
    sample_video: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    source = tmp_path / "same.mp4"
    source.write_bytes(sample_video.read_bytes())

    assert cli.main([str(source), "0:01-0:02", "-o", str(source)]) == 1
    assert capsys.readouterr().err.startswith("Error: ")

    assert cli.main([str(source), "--raw", "--overwrite", "-o", str(tmp_path)]) == 1
    assert capsys.readouterr().err.startswith("Error: ")
    assert source.read_bytes() == sample_video.read_bytes()


def test_cli_converts_full_range_video_to_limited(sample_video: Path, tmp_path: Path) -> None:
    ffmpeg, ffprobe = require_ffmpeg()
    source = tmp_path / "full.mp4"
    cmd = [ffmpeg, "-loglevel", "error", "-i", str(sample_video), "-vf", "scale=out_range=pc", str(source)]
    subprocess.run(cmd, check=True)

    def pix_fmt(path: Path) -> str:
        probe = [ffprobe, "-v", "error", "-select_streams", "v", "-show_entries", "stream=pix_fmt", "-of", "csv=p=0"]
        return subprocess.check_output([*probe, str(path)], text=True).strip()

    assert pix_fmt(source) == "yuvj420p"
    assert cli.main([str(source), "-o", str(tmp_path / "out")]) == 0
    assert pix_fmt(tmp_path / "out" / "full.mp4") == "yuv420p"


def test_launcher_works_outside_repo_and_through_symlink(tmp_path: Path) -> None:
    launcher = Path(__file__).resolve().parent.parent / "clip"
    link = tmp_path / "clip"
    link.symlink_to(launcher)
    for command in (launcher, link):
        proc = subprocess.run([str(command), "--version"], cwd=tmp_path, capture_output=True, text=True, check=False)
        assert proc.returncode == 0, proc.stderr


def test_cli_remote_short_video_downloads_once(
    sample_video: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[TimeRange | None] = []

    def fake_fetch(url: str, *, cookies_from_browser: str | None = None) -> SourceMetadata:
        return SourceMetadata(video_id="abc123", title="Short Reel", extractor="Instagram", duration=6.0)

    def fake_download(
        url: str,
        work_dir: Path,
        *,
        time_range: TimeRange | None = None,
        cookies_from_browser: str | None = None,
        raw: bool = False,
        audio_only: bool = False,
    ) -> Path:
        calls.append(time_range)
        target = work_dir / "source_full.mp4"
        target.write_bytes(sample_video.read_bytes())
        return target

    monkeypatch.setattr(cli, "fetch_metadata", fake_fetch)
    monkeypatch.setattr(cli, "download_video", fake_download)

    out_dir = tmp_path / "clips"
    code = cli.main(["https://example.com/reel/1", "0:01-0:02", "0:03-0:04", "-o", str(out_dir)])
    assert code == 0
    assert calls == [None]
    assert len(list(out_dir.glob("short-reel_abc123_*.mp4"))) == 2


@pytest.mark.parametrize(
    ("errors", "expected_calls", "succeeds"),
    [
        (["ERROR: ffmpeg exited with code 8"], 2, True),
        (["ERROR: unable to download video data: HTTP Error 403: Forbidden"] * 2, 3, True),
        (["ERROR: ffmpeg exited with code 8"] * 3, 3, False),
        (["ERROR: [youtube] abc: This video is unavailable"], 1, False),
    ],
)
def test_download_retries_refused_requests(
    errors: list[str], expected_calls: int, succeeds: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = 0

    def fake_run(cmd: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        nonlocal calls
        calls += 1
        if calls <= len(errors):
            return subprocess.CompletedProcess(cmd, 1, stdout="", stderr=errors[calls - 1])
        target = tmp_path / "source.mp4"
        target.write_bytes(b"video")
        return subprocess.CompletedProcess(cmd, 0, stdout=f"{target}\n", stderr="")

    monkeypatch.setattr(download.subprocess, "run", fake_run)

    if succeeds:
        assert download_video("https://example.com/v", tmp_path, time_range=TimeRange(1.0, 3.0)).is_file()
    else:
        with pytest.raises(DownloadError):
            download_video("https://example.com/v", tmp_path, time_range=TimeRange(1.0, 3.0))
    assert calls == expected_calls


def test_cli_remote_long_video_falls_back_when_section_fails(
    sample_video: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    calls: list[TimeRange | None] = []

    def fake_fetch(url: str, *, cookies_from_browser: str | None = None) -> SourceMetadata:
        return SourceMetadata(video_id="xyz789", title="Long Doc", extractor="Youtube", duration=600.0)

    def fake_download(
        url: str,
        work_dir: Path,
        *,
        time_range: TimeRange | None = None,
        cookies_from_browser: str | None = None,
        raw: bool = False,
        audio_only: bool = False,
    ) -> Path:
        calls.append(time_range)
        if time_range is not None:
            raise DownloadError("section download unsupported")
        target = work_dir / "source_full.mp4"
        target.write_bytes(sample_video.read_bytes())
        return target

    monkeypatch.setattr(cli, "fetch_metadata", fake_fetch)
    monkeypatch.setattr(cli, "download_video", fake_download)

    out_dir = tmp_path / "clips"
    code = cli.main(["https://example.com/watch?v=xyz789", "0:01-0:03", "-o", str(out_dir)])
    assert code == 0
    assert calls == [TimeRange(1.0, 3.0), None]
    assert "Downloading the whole video instead" in capsys.readouterr().err
    assert len(list(out_dir.glob("long-doc_xyz789_00m01s-00m03s.mp4"))) == 1
