## Verification
Run `./scripts/check.sh` (`ruff check .`, `pyright`, `pytest`) before claiming work is done.

## Architecture
- `clip` — Shell launcher invoking `venv/bin/python -m clipper`
- `clipper/cli.py` — Argument parsing, local vs. remote orchestration, output naming
- `clipper/download.py` — `yt-dlp` metadata lookup and download/section wrapper
- `clipper/media.py` — `ffmpeg` / `ffprobe` trimming and CFR H.264/AAC normalization
- `clipper/timestamps.py` — Timestamp and range parsing (`START-END`, `START+DUR`)
- `tests/` — Unit and real-`ffmpeg` integration tests

## Non-obvious gotchas
- Invoke `yt-dlp` via `sys.executable -m yt_dlp`, not a bare `yt-dlp` binary, so it always uses the repo `venv`.
- Videos `<= 120s` are downloaded once and trimmed locally to avoid unnecessary requests (especially for Instagram/TikTok rate limits).
- Default transcode targets CFR H.264 (`yuv420p`) + 48kHz AAC so clips avoid VFR audio drift in Premiere, Resolve, Final Cut, and CapCut.

## Docs (read on demand)
- `docs/v2-plan.md` — Architecture and cost plan for keyword/description search + LLM clip selection.
