# YouTube video → Instagram posts

**Date:** 2026-12-27
**Status:** Approved 2026-12-27
**Research:** `.claude/research/2026-12-27-youtube-to-carousel.md`
**Extends:** `2026-08-31-telegram-to-instagram-pipeline-design.md` (same stages, same state machine)

Items marked **(call)** are proposals by the author, not operator decisions.

## 1. Intent

The operator sends the bot a YouTube link. The pipeline takes in what the video
says and shows, then makes Instagram carousels from it.

- **Link only:** summarise the video in the order it explains things.
- **Link plus a prompt:** make the post the prompt asks for, from the video.

Today a YouTube link yields 132 characters of page footer, which the pipeline can
mistake for a source.

## 2. Goals, non-goals, anti-goals

**Goals**
- Captions when the video has them; speech-to-text on the phone when it does not.
- Posts follow the video's order.
- A short video becomes one carousel. A long one becomes Part 1, 2, 3…, each
  previewed and approved on its own.
- Relevant screenshots from the video appear in the slides.
- The pipeline stays consistent: every step lives in the stage that already owns
  that kind of work.

**Non-goals**
- YouTube links in watched channels (behaviour there is unchanged) **(call)**.
- Playlists, live streams, private, members-only or age-restricted videos.
- Reels or video output. Cloud speech-to-text.

**Anti-goals** (failure even if it technically works)
- A second pipeline beside the first, with its own queue, statuses or approval.
- A post that states something the video did not say.
- A transcription that holds up every other post.

## 3. Constraints

- Production is the phone: 4 GB RAM, 8 slow cores, Android 9, Termux.
- LLM calls are OpenRouter free models, 1000 requests a day for the whole account.
- Stage contract from the original spec: a stage takes an item and returns fields;
  `status` is the state machine; the approval gate belongs to the operator only.
- Keep it small. Phone setup goes in `phone-server-setup`, pipeline code goes here.

## 4. Approaches considered

| | Approach | Trade-off |
|---|---|---|
| **A (picked)** | Video handled inside the existing stages; parts are normal items | Item creation must learn about parts |
| B | Transcript treated as a linked article | Smallest, but one deck only and loses order, detail and screenshots |
| C | Separate video service on the phone | Best isolation, but another service to run |

The operator picked A on 2026-12-27, on condition that the pipeline stays
consistent: its own extraction, processing and later stages, as in the original
requirement.

## 5. Design: the same stages, end to end

No new statuses. No new stage in the registry.

| Status → stage | Today | Added for a video |
|---|---|---|
| intake | DM becomes an item | nothing |
| `ingested` → **extract** | links to text, images to descriptions | transcript with timestamps, chapters, still frames |
| `extracted` → **triage** | route the item, or drop it | decide one carousel or a series; create the parts |
| `triaged` → **research** | gather evidence as notes | gather notes from the transcript, in order; pick and rate screenshots |
| `researched` → **synthesize** | notes to brief | ordered brief instead of a merged one |
| `synthesized` → **compose** | brief to slides | keep order, show part number, credit the video |
| `composed` → **render** | slides to images | nothing |
| `rendered` → **preview** | album and buttons | one line: part number and video title |
| approve → publish | | nothing |

```
link ─ extract ─ triage ─┬─ Part 1 ─ research ─ synthesize ─ compose ─ render ─ preview
                         ├─ Part 2 ─ (same)
                         └─ Part 3 ─ (same)
```

### 5.1 Extract

A new module, `src/pipeline/youtube.py`, sits beside `reddit.py` and plays the same
role: `extract` recognises the link and asks the module for its content.

1. Pull the 11-character video id from the link and build a clean URL from it.
   Nothing else from the message reaches a command line.
2. Read title, channel, length, chapters and captions with yt-dlp. Order of
   preference: human captions in the spoken language, then automatic captions in
   the spoken language, then Whisper.
3. Download a 720p video-only file and save one still about every 15 seconds in one
   ffmpeg pass over keyframes. Then delete the video file.

Output is `extracted.video`: id, url, title, channel, duration, chapters, caption
source, transcript segments `{start, text}`, frames `{t, path}`. Later stages read
only this, so no stage after extract touches YouTube. Other links and images in the
same message are extracted as they are today.

**Whisper without blocking.** Transcribing an hour takes about 3 hours, and the worker waits for its whole batch. So extract starts transcription as one
background process and defers the item with the existing `Retryforever` (no attempt
spent, checked again in 60 s). Audio is cut into 10-minute chunks and each finished
chunk is saved, so a restart loses at most one chunk. One transcription runs at a
time, at low priority. `extract` must check the video before its other links, and
must not let `_extract_urls` swallow the defer (it gathers with
`return_exceptions=True`).

**Model:** whisper.cpp with large-v3-turbo, quantized to q4_0 (474 MB file). Tested
2026-12-27. Errors are against human transcripts (an 18-minute Indian-accented English
talk; 10 minutes of read Hindi), speed and memory are from the phone.

| Model | English errors | Hindi errors | Time ÷ audio length | Peak memory |
|---|---|---|---|---|
| base q4_0 | 8.9% | 100% (unusable) | 0.4 | 181 MB |
| small q4_0 | 6.9% | 91% (unusable) | 1.0 | 353 MB |
| medium q5_0 | 5.3% | 71% | not measured | not measured |
| **large-v3-turbo q4_0** | **4.5%** | **52%** | **3.0** | **796 MB** |
| large-v3 q5_0 | 11.1% | 58% | not measured | not measured |

A 1-hour video takes about 3 hours. The speed held over a sustained 10-minute chunk. Use
q4_0 only: q5_0 of the same model ran at 20x. Hindi is readable but misspelt, so it is
good enough for notes, not for quoting. The model path is a setting.

### 5.2 Triage

Triage already routes items and lets operator DMs through. For a video it also
decides the split.

- **Link only, up to 12 minutes:** one carousel.
- **Link only, longer:** a series, one part per 10–15 minutes, at most 6 parts.
  Above about 90 minutes the parts get longer instead of more numerous.
- **With a prompt:** one carousel answering it, unless the prompt asks for a series
  **(call)**. One cheap LLM call decides this.
- **Where to cut:** at chapter boundaries. With no chapters, one LLM call lists the
  topic changes with timestamps. If that fails or its timestamps are invalid, cut
  into equal lengths at segment boundaries.

The thresholds are judgement and live as named constants.

**Parts are ordinary items.** The original item becomes Part 1. The others are
inserted at `triaged`, each holding only its own slice of transcript and frames.
One new nullable JSON column, `series`:
`{parent, part, of, start, end, part_title}`. A single database method writes
Part 1's slice and inserts the siblings in one transaction. If `series` is already
set, the split is skipped, so a retry never creates parts twice. Siblings keep the
chat id and leave the message id empty, so the existing uniqueness rule holds.

`series` is not cleared by a requeue. A part sent back to `ingested` re-extracts
only its own time range, and one sent back to `extracted` is not split again.

### 5.3 Research

`research_or_enumerate` in `__main__.py` already routes by kind of request. It gets
one more route, checked first: an item with `extracted.video` goes to a new
`stages/video_notes.py`.

- One LLM call reads the part's transcript slice (and the prompt, if any) and
  returns points `{t, claim, detail, quote}`.
- Code then enforces what the prompt only asks for: a point whose quote is not in
  the transcript is dropped, and points are sorted by time.
- Fewer than 3 surviving points is a retryable failure.
- Each point is saved in the existing note shape (`question`, `claim`, `detail`,
  `confidence`, `sources`) plus `t`. The source is the video link at that second.
  `intent` is `video`.
- For the best moments, take the nearest frame, skip near-black and near-duplicate
  ones, and rate up to 2 per part with the vision step extract already uses. They
  join `image_descriptions`, exactly as research adds its background photo today.
  If vision is down and `vision_optional` is on, the part ships without them.

**Web research is skipped**, unless the prompt asks for outside information. The
same LLM call reports that. When it does, the existing `research()` also runs and
its notes are added after the video's.

### 5.4 Synthesize and compose

- **Synthesize** gets a third prompt beside news and list: keep the notes' order,
  credit claims to the speaker, up to 500 words instead of 250.
- **Compose** gets a video instruction like the existing one for lists: slides in
  brief order, "Part 2 of 4" on the first slide, claims worded as the video's.
- Code, not the model, adds the credit line to the caption: video title, channel
  and link.
- Existing deck checks, trimming, Regenerate and edits work unchanged.

### 5.5 Preview and publish

The preview adds one line, such as `Part 2 of 4 · <video title>`. If an earlier part
is not published yet it also says so, because approving publishes immediately. It
warns and does not block **(call)**.

## 6. Failures

| What goes wrong | What happens |
|---|---|
| Private, removed, live, age-restricted, or over 3 hours | Fails at once; the bot says why |
| Network error or YouTube throttling | Normal retry with backoff |
| yt-dlp out of date (download refused) | Fails after retries; the message names yt-dlp as the likely cause |
| No captions and Whisper fails | Fails after retries; never a post from the title alone |
| Frames cannot be fetched | Ships without screenshots |
| LLM daily limit reached | Existing defer until the limit resets |

yt-dlp is pinned and updated by a normal deploy, not by itself: the phone holds
secrets, so it should not install unreviewed code **(call)**.

## 7. Security and rights

- The link is untrusted. Only a validated video id is used, and commands run as
  argument lists, never through a shell.
- Every download has a timeout and a size limit, and stays inside the media folder.
- Transcript text is untrusted input to the model, like web pages today. The
  approval gate remains the final protection.
- No YouTube login or cookies.
- YouTube's terms appear to bar this kind of downloading, and credit is not
  permission. The design limits exposure (few frames, credit, link) but does not
  remove it. This is the operator's risk to accept.

## 8. Storage

Audio and video files are deleted once used. Frames and the transcript live in a
shared `media/video/` folder. Retention removes them on its existing schedule, using
the paths each item records, and its existing guard protects files another live part
still uses.

## 9. Phone setup (`phone-server-setup` repo)

Install yt-dlp with its JavaScript helper, whisper.cpp built at the tested commit,
and the model file. New settings: the paths to the Whisper program and model. With
these unset, videos that have captions still work.

## 10. How we know it works

- Tests for: link parsing, splitting, one-time part creation, quote checks, ordering,
  and a transcription that resumes after a restart.
- Existing tests for news and list posts still pass.
- On the phone, end to end up to the preview:
  1. a short captioned video → one carousel
  2. a 1-hour captioned video → a series, in order
  3. a video without captions → posts, while another item keeps moving
  4. a link with a prompt → one carousel that answers it

## 11. Left to the builder

Prompt wording, frame similarity method, exact function names, chunk stitching, and
the tuning of thresholds after seeing real output.

## 12. Known unknowns

- How well the free models pick points and topic changes from a real transcript.
- Whisper running at the same time as slide rendering and the local vision model on 4 GB.
- Whether YouTube starts demanding a bot check from the phone's network.
