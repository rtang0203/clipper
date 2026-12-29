## Verification
Run `./scripts/check.sh` (`ruff check .`, `pyright`, `pytest`) before claiming work is done.

## Architecture
- `clip` — Shell launcher invoking `venv/bin/python -m clipper`
- `clipper/cli.py` — Argument parsing, local vs. remote orchestration, output naming
- `clipper/find.py` — `clip find` command: search, rank videos, preview, suggest shots, prompt, save via `cli.run`
- `clipper/scenes.py` — Cut detection, splitting into clip-length shots, frame extraction
- `clipper/judge.py` — Gemini REST client (`generate_json`), video ranking and shot picking; reads `GEMINI_API_KEY` from the environment or `.env`
- `clipper/search.py` — YouTube keyword search via `yt-dlp` (`SearchResult`, `search_youtube`)
- `clipper/download.py` — `yt-dlp` metadata lookup and download/section wrapper
- `clipper/media.py` — `ffmpeg` / `ffprobe` trimming and CFR H.264/AAC normalization
- `clipper/timestamps.py` — Timestamp and range parsing (`START-END`, `START+DUR`)
- `tests/` — Unit and real-`ffmpeg` integration tests

## Non-obvious gotchas
- Invoke `yt-dlp` via `sys.executable -m yt_dlp`, not a bare `yt-dlp` binary, so it always uses the repo `venv`.
- Videos `<= 120s` are downloaded once and trimmed locally to avoid unnecessary requests (especially for Instagram/TikTok rate limits).
- Default transcode targets CFR H.264 (`yuv420p`) + 48kHz AAC so clips avoid VFR audio drift in Premiere, Resolve, Final Cut, and CapCut.
- `yt-dlp` needs a JavaScript runtime for YouTube and only looks for deno unless told otherwise, so `_base_ytdlp_cmd` turns on Node. `yt-dlp[default]` installs the matching `yt-dlp-ejs` version. Without Node, downloads still run but fail more often, and `--no-warnings` hides the reason.
- YouTube refuses some downloads at random with a 403. `_run_download` tries up to 3 times. For time ranges `yt-dlp` hides the 403 and only prints `ffmpeg exited with code 8`.
- Previews use YouTube's HLS formats because direct low-resolution files often return 403. `--download-sections` on long videos is slow (minutes) for the same job, so `clip find` previews whole videos and caps their length instead.
- Clip times come from local cut detection. Gemini only picks shot indexes, so it can't invent timestamps.
- `clip find` uses `--flat-playlist` so a search is one fast request. Chapters and captions need a full per-video fetch (several seconds each), so only do that for shortlisted videos.

## Docs (read on demand)
- `docs/v2-plan.md` — Architecture and cost plan for keyword/description search + LLM clip selection.
