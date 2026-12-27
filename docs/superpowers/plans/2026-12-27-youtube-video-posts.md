# YouTube Video Posts Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A YouTube link sent to the bot becomes one ordered carousel, or a series of parts for a long video, through the existing stages.

**Architecture:** `youtube.py` and `whisper.py` are leaf modules that `extract` calls, like `reddit.py`. Everything later reads only `extracted.video`. Triage splits long videos into sibling items; a third research route writes ordered, quote-checked notes; synthesize and compose each gain a video prompt.

**Tech Stack:** Python 3.13+, aiosqlite, yt-dlp (subprocess), ffmpeg, whisper.cpp (`whisper-cli`), Pillow, pytest.

**Spec:** `docs/superpowers/specs/2026-12-27-youtube-video-posts-design.md`

## Global Constraints

- No new statuses, no new stage in the registry. The approval gate is untouched.
- Only operator DMs (`item.source == "dm"`) get video treatment.
- One carousel up to 12 minutes; otherwise parts of 10–15 minutes, at most 6; refuse over 3 hours.
- Only a validated 11-character video id reaches a command; commands are argument lists, never a shell; child processes get an allowlisted environment (no secrets).
- Every download has a timeout and a size limit and stays under `settings.media_dir/video`.
- Transcription: 10-minute chunks, one at a time, `nice`, defers with `Retryforever` every 60 s.
- Tests are offline. Lint: `./.venv/bin/ruff check src tests scripts`.

## Data shapes

```python
extracted["video"] = {
  "id": str, "url": str, "title": str, "channel": str, "duration": int,
  "language": str, "caption_source": "human" | "auto" | "whisper",
  "chapters": [{"t": int, "title": str}],
  "segments": [{"t": float, "text": str}],
  "frames": [{"t": float, "path": str}],
}
item.series = {"parent": int, "part": int, "of": int, "start": float, "end": float, "title": str}  # or None
```

## Review Focus

1. A link with a tracking suffix, `shorts/`, `live/`, `embed/`, `youtu.be` or `m.` host → same video id; a look-alike host → not a video. (Task 1)
2. A video whose only human captions are a translation → the spoken-language automatic captions win. (Task 1)
3. A prompt that just says "summarise this" with a long video → still a series, as if no prompt. (Task 3)
4. The process restarts between splitting and finishing triage → no duplicate parts. (Task 3)
5. Hindi transcript → quote checking still matches words that contain vowel signs. (Task 4)

---

### Task 1: Read a video (`youtube.py`)

**Files:** Create `src/pipeline/youtube.py`, `tests/test_youtube.py`. Modify `pyproject.toml`, `uv.lock`.

**Interfaces — Produces:**
- `video_id(url: str) -> str | None`
- `async def run(cmd: list[str], timeout: float) -> tuple[int, bytes, str]` (allowlisted env, kills on timeout or cancel)
- `async def info(vid: str) -> dict` (yt-dlp JSON; raises `Terminal` / `Retryable`)
- `pick_captions(info: dict) -> tuple[str, str] | None` → `(language key, "human" | "auto")`
- `parse_json3(raw: dict) -> list[dict]` → segments
- `async def captions(vid, info, folder) -> tuple[list[dict], str] | None`
- `async def download_audio(vid, folder) -> Path`
- `async def frames(vid, folder) -> list[dict]` (never raises except `CancelledError`; `[]` on failure)
- `def cut(video: dict, start: float, end: float) -> dict` (segments, frames, chapters in range)
- `MAX_DURATION_S = 3 * 3600`, `FRAME_EVERY_S = 15`

- [ ] **Step 1: Failing tests**
  - `test_video_id_accepts_every_link_shape`: `watch?v=ID&t=3s`, `watch?app=desktop&v=ID`, `youtu.be/ID?si=x`, `/shorts/ID`, `/live/ID`, `/embed/ID`, `m.youtube.com` → `ID`
  - `test_video_id_refuses`: `youtube.com.evil.com/watch?v=ID`, `/playlist?list=x`, `/@channel`, a 10-character id, `v=--exec=aaaa` → `None`
  - `test_spoken_language_auto_beats_a_translated_human_track`: language `hi`, human `en`, auto `hi-orig` → `("hi-orig", "auto")`; human `hi` → `("hi", "human")`; only human `en` → that; `live_chat` ignored; nothing → `None`
  - `test_parse_json3_drops_append_events_and_blank_lines`
  - `test_info_classifies`: "Private video" → `Terminal`; live → `Terminal`; duration 10801 → `Terminal`; "Sign in to confirm you're not a bot" → `Retryable`; unknown error → `Retryable` naming yt-dlp
  - `test_children_do_not_inherit_secrets`: with `TELEGRAM_BOT_TOKEN` set, `run([sys.executable, "-c", print env])` does not show it
  - `test_cut_keeps_only_the_range`
  - `test_frames_failure_is_survivable` → `[]`
- [ ] **Step 2:** `./.venv/bin/python -m pytest tests/test_youtube.py -q` → fails on import
- [ ] **Step 3: Implement.** yt-dlp runs as `sys.executable -m yt_dlp --ignore-config --no-playlist --js-runtimes node`. Captions reuse the fetched info through `--load-info-json`. Format `bv*[vcodec^=avc1]/bv*/b` with `-S res:720`. Frames use `-skip_frame nokey` and `select='isnan(prev_selected_t)+gte(t-prev_selected_t,15)',showinfo`; read real timestamps from `pts_time`. Delete the video file in `finally`.
- [ ] **Step 4:** same command → all pass
- [ ] **Step 5:** pin `yt-dlp` and `yt-dlp-ejs` in `pyproject.toml`, `uv lock`, commit `feat: read a youtube video's captions and frames`

### Task 2: Speech-to-text and extract wiring

**Files:** Create `src/pipeline/whisper.py`, `tests/test_whisper.py`. Modify `src/pipeline/stages/extract.py`, `src/pipeline/config.py`, `.env.example`; test in `tests/stages/test_extract.py`.

**Interfaces:**
- Consumes: Task 1.
- Produces: settings `whisper_bin`, `whisper_model` (`WHISPER_BIN`, `WHISPER_MODEL`, default empty); `whisper.transcript(vid, language, folder, settings) -> list[dict]` (raises `Retryforever(retry_after_s=60)` while running, `Retryable` on failure, `Terminal` when unset); `extract` output gains `video`.

- [ ] **Step 1: Failing tests**
  - `test_first_call_starts_one_job_and_defers`; a second call while running defers without a second job
  - `test_finished_job_returns_segments_with_chunk_offsets`: second chunk's 5.0 s → 605.0
  - `test_restart_resumes_after_saved_chunks`: chunk 0 on disk → Whisper runs only for chunk 1
  - `test_failed_job_reports_once_then_may_restart`
  - `test_no_captions_and_no_whisper_is_terminal`
  - extract: `test_dm_video_fills_extracted_video_and_is_not_fetched_as_a_page`; `test_channel_youtube_link_is_unchanged`; `test_transcribing_defer_escapes_extract`; `test_part_reextracts_only_its_range`
- [ ] **Step 2:** run both files → new tests fail
- [ ] **Step 3: Implement.** Jobs live in a module dict keyed by video id behind one semaphore. Chunk results are written to a temp name then renamed. The finished transcript is `video/<id>.transcript.json`; audio and chunks are deleted. Extract resolves the video **before** its other links.
- [ ] **Step 4:** run → pass. **Step 5:** commit `feat: a dm'd video is extracted, with on-device transcription when it has no captions`

### Task 3: Series in the database and triage

**Files:** Create `src/pipeline/series.py`, `tests/test_series.py`. Modify `src/pipeline/db.py`, `models.py`, `stages/triage.py`, `tests/test_llm_role_routing.py`.

**Interfaces — Produces:**
- `Item.series: dict | None`; column `series TEXT` (nullable JSON, migrated)
- `Database.split_item(item: Item, slices: list[dict]) -> None`, each slice `{"series": dict, "extracted": dict}`
- `series.request_text(raw: str) -> str` (message without links)
- `series.part_count(duration: float) -> int`
- `series.cut_points(video: dict, parts: int, topics: list[dict]) -> list[dict]` → `[{"start","end","title"}]`
- `async series.plan(item, llm, settings) -> list[dict]` → slices, `[]` for a single carousel

- [ ] **Step 1: Failing tests**
  - `part_count`: 720 s → 1; 721 s → 2; 3600 s → 5; 10800 s → 6
  - `cut_points` snaps to chapters; with none, to segment starts; parts are contiguous, cover 0 to duration, never empty
  - `plan`: link only, 10 min → `[]` and no LLM call; link only, 1 h with chapters → 5 slices, no LLM call; no chapters → one call, invalid timestamps ignored; prompt → one call, `posts: 1` → `[]`, `posts: 0` → length rule, `posts: 3` → 3; a bad reply falls back to the length rule; `Retryforever` escapes
  - `split_item`: siblings at `triaged` with same chat id, null message id, own slices; Part 1 updated
  - `triage` on an item with `series` set does not split again
- [ ] **Step 2:** run → fail
- [ ] **Step 3: Implement.** Plan schema `{"posts": integer 0-6, "topics": [{"t": integer, "title": string}]}`: 0 = whole-video summary, 1 = a specific question, N = the number asked for. Part length target 750 s. Cut = the boundary nearest each even split, within half a part; else the nearest segment start. `split_item` writes everything, then commits once.
- [ ] **Step 4:** run plus `tests/test_db.py tests/stages/test_triage.py tests/test_requeue.py` → pass. **Step 5:** commit `feat: a long video becomes a series of ordinary items`

### Task 4: Ordered notes and screenshots (`stages/video_notes.py`)

**Files:** Create `src/pipeline/stages/video_notes.py`, `tests/stages/test_video_notes.py`. Modify `src/pipeline/__main__.py` (`research_or_enumerate`), role census test.

**Interfaces — Produces:** `async video_notes(item, llm, http, settings) -> dict` returning `research`, `intent="video"`, `clauses`, `gaps`, `extracted`; `locate(quote: str, segments: list[dict], near: float) -> float | None`.

- [ ] **Step 1: Failing tests**
  - points out of order → notes sorted by where the quote is spoken, source `https://www.youtube.com/watch?v=ID&t=754s`
  - an invented quote is dropped; punctuation and case differences are not; a quote spanning two segments matches; a Devanagari quote matches
  - fewer than 3 points → `Retryable`
  - 2 vision calls at most; near-black and near-identical frames skipped; a vision outage with `vision_optional` still returns notes
  - rerun does not duplicate earlier video images
  - `needs_web: true` with a prompt → `research` runs and its notes follow; if it finds nothing, the video notes ship with a gap; link only → never runs
  - routing: an item with `extracted.video` never calls `enumerate_items`
- [ ] **Step 2:** run → fail
- [ ] **Step 3: Implement.** One `llm.good` call; transcript lines as `[seconds] text`, packed with `budget.pack`. Words are split on whitespace and stripped of Unicode punctuation (not `\w`, which breaks Devanagari). A match is the whole quote, or a run of at least 5 consecutive words. Frames compared by 8×8 grey average hash, distance under 6 = same; mean brightness under 16 = black.
- [ ] **Step 4:** run → pass. **Step 5:** commit `feat: video research keeps the video's order and quotes it`

### Task 5: Brief, slides, caption, preview

**Files:** Modify `stages/synthesize.py`, `stages/compose.py`, `approval/bot.py`; tests beside each.

**Interfaces — Produces:** `series.label(item) -> str` (`"Part 2 of 4 · <video title>"`, or `"Video · <title>"`, or `""`); `series.credit(item) -> str`.

- [ ] **Step 1: Failing tests**
  - synthesize with `intent="video"` uses `VIDEO_SYSTEM` (says to keep note order; 500 words)
  - compose prompt for a video has the ordered-deck block, and "Part 2 of 4" for a part; news and list prompts unchanged
  - caption contains title, channel and `https://youtu.be/ID` even when the model omits them, and starts with `Part 2 of 4`
  - preview shows the label, and `Part 1 is not published yet` until it is; non-video preview unchanged
- [ ] **Step 2:** run → fail. **Step 3:** implement. `send_preview_stage` gets `db` to look up earlier parts. **Step 4:** run → pass
- [ ] **Step 5:** commit `feat: video decks keep the video's order and credit it`

### Task 6: Retention, docs, full check

**Files:** Modify `src/pipeline/retention.py`, `docs/usage.md`, `docs/setup.md`, `docs/architecture.md`; test `tests/test_retention.py`.

- [ ] **Step 1: Failing test:** frames of a rejected item are deleted; a frame a live item also lists is kept; `video/` itself is never removed
- [ ] **Step 2:** add `"video"` to `SHARED_MEDIA_DIRS`; `load_candidates` includes `extracted.video` frame and transcript paths
- [ ] **Step 3:** full suite and ruff pass; break the quote check, the split guard and the environment allowlist in turn, confirm a test fails each time, revert
- [ ] **Step 4:** commit `feat: retention covers video frames`

### Task 7: Model choice, phone setup, review

- [ ] **Step 1:** Compare bigger Whisper models: accuracy on long English (Indian accent) and Hindi clips on the Mac, speed and memory on the phone. Pick the most accurate one that fits memory and finishes a 1-hour video overnight at worst. Record it in the spec.
- [ ] **Step 2:** `../news-bot-phone`: script that builds whisper.cpp at the tested commit and fetches the model with a checked SHA-256; `WHISPER_BIN` / `WHISPER_MODEL` in `apps/newsbot.toml`
- [ ] **Step 3:** Run extract on the phone from a copy, outside the live service: a captioned video, a 1-hour video, a captionless video
- [ ] **Step 4:** Independent review with the security checklist, then tester
- [ ] **Step 5:** Deploying needs a push to `main`; ask the operator first
