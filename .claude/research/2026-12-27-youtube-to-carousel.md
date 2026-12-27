# For a self-hosted Telegram-to-Instagram carousel pipeline running natively in Termux on a 4 GB arm64 Android 9 phone, what is the simplest reliable way to turn a YouTube link into (a) a timestamped transcript, (b) on-device speech-to-text when captions are missing, (c) a few relevant screenshots, and (d) an ordered, faithful multi-part summary?
**Date:** 2026-12-27   **Mode:** deep   **Budget:** depth 1, breadth 4   **Agents used:** 5 (this orchestrator + 4)

Evidence labels used below:
- **[tested]** measured on the Mac on 2026-12-27 (supplied by the caller). Nothing here was tested on the phone.
- **[repo]** read in this repository.
- **[snippet]** seen only as a search-result extract of the cited page. The search tool returns extracts, not pages, so no web page was read in full.
- **[inferred]** design judgement or background knowledge with no source.

## Answer

Use yt-dlp for everything from YouTube, whisper.cpp as the only speech engine, ffmpeg for single frames, and one outline call plus one call per part for the summary. New dependencies: yt-dlp (with its yt-dlp-ejs helper), one whisper.cpp binary, one speech model and one small VAD model.

**(a) Transcript.** `pip install -U "yt-dlp[default]"`, with `--js-runtimes node` in the yt-dlp config so the installed Node 26 is used. Fetch json3 captions and info.json. No cookies, no PO-token provider, no second caption library. Pin the working version. When a download fails, upgrade and retry once; keep the old version number for rollback.

**(b) Speech-to-text.** whisper.cpp with VAD, as a background job, only when the video has no captions. **No published speed for any candidate on a Cortex-A53 was found**, so the model choice must come from a benchmark on the phone.

**(c) Screenshots.** Have the outline/part call return a timestamp with each point. Cut one frame per chosen timestamp from the downloaded 720p file using `-ss` before `-i`. Drop black frames and near-duplicates with Pillow, then send survivors to the existing vision step. No scene detection.

**(d) Summary.** Parts come from chapters if present; otherwise from one outline call over the full transcript. Each part is then summarised from its own transcript slice as ordered points `{t, claim, quote}`. Code checks that each quote exists in the slice, and code sorts by time.

## Evidence

### 1. yt-dlp on Termux
- [tested] yt-dlp 2026.12.12 with deno fetched captions, chapters, audio and 720p video without login. 2026.03.17 got 403 on audio and video while captions still worked. Stale versions are therefore the main known failure.
- [snippet] Node is enabled with `--js-runtimes node`; the wiki extract mentions running with restricted permissions (no file system or network) [1]. It is not clear from the extract whether that sentence describes Node or another runtime.
- [snippet] Minimum Node version is 22 [2][3]. Node 26 is above it. Node with this yt-dlp on Termux is untested.
- [snippet] yt-dlp-ejs is a pure-Python wheel (`py3-none-any`), so nothing to compile on bionic [4]. It comes with the `[default]` extra.
- [snippet] Termux route: `pkg install python ffmpeg`, then pip [5]. A user guide reports brotli and curl_cffi need clang there [6]. curl_cffi is optional; skip it.
- deno on Termux: the same guide implies a Termux-maintained package [6]. Not confirmed, and not needed if Node works.
- [snippet] By default yt-dlp picks clients that do not currently need a PO token [7]. The per-client table for late 2026 was not retrieved. Secondary sources say the web client needs tokens for media and subtitles.
- [snippet] Guest limit quoted as about 300 videos/hour [7, via secondary pages]. A few per day is far below it. Bot checks are reported mostly on datacentre IPs [8]. No primary statement on caption 429s was found.
- [snippet] During an August 2026 403 outbreak, the issue thread told users to move to nightly [9]. So: stable normally, nightly (`pip install -U --pre "yt-dlp[default]"`) only if the newest stable also fails.
- youtube-transcript-api returns captions only. Since yt-dlp is needed anyway for audio, video and chapters, a second library adds a failure mode without removing one [inferred].

### 2. Speech-to-text
- [snippet] whisper.cpp memory: tiny about 273 MB, base about 388 MB, small about 852 MB [10][11]. All fit in 1.4 GB on paper; small leaves little headroom beside the running stack.
- [inferred] It suits this phone best: one binary, one model file, native segment timestamps, punctuation, and the same ggml build path as the llama.cpp already compiled there. MIT licence per its model card [snippet, 12].
- **Speed is unknown.** Cost is audio length x real-time factor (RTF). At RTF 1, 10 min takes 10 min and 60 min takes 1 h. At RTF 3: 30 min and 3 h. At RTF 8: 80 min and 8 h. These are arithmetic, not predictions. The child's per-model RTF bands were guesses and are left out on purpose.
- [inferred] The P22 has no dotprod or fp16, so q5_1 may not beat other formats. Since Q4_0 was about 2.5x faster than Q4_K_M in this phone's llama.cpp tests [repo research], a self-quantised q4_0 Whisper file is worth one extra benchmark row.
- Languages: `.en` models handle English only. Hindi and Hinglish need a multilingual model. No usable figure for tiny/base/small on Hindi or Indian-accented English was found. A repo benchmarking Indian-English ASR exists [13] and was not read.
- Other engines:
  - Moonshine through sherpa-onnx: English option; the child found no Hindi in its v2 language list [14]. Needs onnxruntime, a separate VAD, and timestamps rebuilt from VAD chunks. Licence varies by model.
  - Vosk small: about 50 MB, about 300 MB RAM [15]. Has Indian-English and Hindi models and word timestamps, but no punctuation.
  - Parakeet 0.6B class: judged too heavy, no measurement found [inferred]. SenseVoice: no Hindi.

**Benchmark shortlist, in order.** "Seen" means the file name appeared in a repo listing or file page. No URL was downloaded.

| # | File | URL | Status | Why |
|---|---|---|---|---|
| 1 | `ggml-base-q5_1.bin` | https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-base-q5_1.bin | seen [16] | Multilingual default candidate |
| 2 | `ggml-tiny-q5_1.bin` (32.2 MB) | https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-tiny-q5_1.bin | seen [12] | Speed floor |
| 3 | `ggml-base.en-q5_1.bin` | https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-base.en-q5_1.bin | **unverified name** | English accuracy at the same size. The f16 `ggml-base.en.bin` (148 MB) is seen [12] |
| 4 | `ggml-small-q5_1.bin` (182 MB) | https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-small-q5_1.bin | seen [17] | Hindi/Hinglish quality ceiling, probably slow |
| 5 | `vosk-model-small-en-in-0.4.zip` | https://alphacephei.com/vosk/models/vosk-model-small-en-in-0.4.zip | name seen, **URL unverified** | Fallback only if every Whisper model is too slow |

VAD model: `ggml-silero-v6.2.0.bin`, https://huggingface.co/ggml-org/whisper-vad/resolve/main/ggml-silero-v6.2.0.bin (file seen in a commit page [18], URL unverified).

Benchmark: one 10-minute clip each of English, Indian-accented English and Hinglish; 16 kHz mono wav; threads 4 and 8; record wall time, peak RSS, and whether the main pipeline stays healthy. Flags to try (from memory, check `--help`): `--vad -vm <file>`, `-bs 1 -bo 1`, `-t`, JSON output. Leave `-ac` alone at first because it can hurt timestamps.

### 3. Screenshots
- [snippet] `-ss` before `-i` seeks by keyframe and is very fast [19]; since ffmpeg 2.1 it is also frame-accurate when transcoding [20].
- [snippet] Closest research support: Chapter-Llama predicts chapter boundaries from speech alone, takes video frames only at those points, and handles hour-long video in one pass. It reports F1 45.3 against 26.7 for the earlier method on VidChapters-7M [21][22]. Limits: that is a fine-tuned model scored on chaptering, not a free general model scored on screenshot quality.
- [inferred] Whole-video scene detection decodes every frame, and cut count says little about relevance: talking heads yield few cuts, edited videos many.
- [repo] Pillow is already a dependency; numpy and imagehash are not. A 9x8 greyscale dHash is about ten lines of Pillow.
- [repo] `video_frame()` already runs ffmpeg with a timeout. Adding an optional start time is a small change. Keep its scale-before-`thumbnail` order, which exists to limit memory.
- Storyboards: tile sizes and intervals were not confirmed. Skip them, since the 720p file is only about 29 MB/hour [tested].

Command (not run on the phone):

`ffmpeg -nostdin -y -loglevel error -ss <T> -i v.mp4 -vf scale=1280:-2 -frames:v 1 -q:v 2 f.jpg`

Take T a second or two after the cue. Two candidates per part costs at most 2 vision calls per part: 2 for a short video, 8 for a four-part one. If vision is unavailable, ship without a picture or use the frame unrated; `vision_optional` already supports the first.

### 4. Ordered summary
- [repo] `budget.py` allows about 127k characters per call on the 262k-context models, so a 64k-character transcript fits in one outline call. Beyond roughly two hours it would be trimmed in the middle, so split it first.
- [snippet] Models use information at the start and end of long inputs better than the middle [23]. A slice per part keeps each input short, which argues against one pass over the whole transcript.
- [snippet] In BooookScore, incremental updating gave more detail but lower coherence than hierarchical merging [24]. Independent parts need neither a running summary nor a merge step.
- [snippet] Single-pass chaptering of hour-long transcripts is feasible [21][22]. No source shows a free general model does it as well. No comparison with TextTiling or embeddings was found; one LLM call avoids a dependency.
- [repo] Three existing behaviours conflict with this feature:
  - `_primary_notes` writes one note per linked page. That is too thin for a whole part, so a video part should produce several ordered notes from one call.
  - `synthesize` compresses to 250 words and does not ask for order. For video, build the brief from the ordered points in code, or give it an order-preserving prompt.
  - `verify.py` is advisory and deliberately checks against notes and the brief, not page text. A wrong note would pass. The quote check must run when notes are made.
- Limits of the quote check: it proves the words were said, not that the claim follows from them. It also passes names the transcript misheard. Take spellings from the title and description, and never let the model "correct" a name from memory.

**Number of parts [inferred, tune it].** Up to about 12 minutes: one carousel. Longer: about one part per 10 to 15 minutes, capped at 6. With chapters, merge neighbouring short chapters up to that count rather than making one part per chapter. Drop sponsor and intro/outro segments.

**Model calls [inferred].** One outline call (none with chapters), then one points call per part, then the usual compose and check calls. At the current 26 calls per post, six parts would be at most about 156 of the 1000 daily requests. Real use should be lower because web research is skipped.

### 5. Terms and copyright (facts, not legal advice)
- [snippet] YouTube's terms restrict automated access and downloading except where the service or YouTube permits it [25; clause text seen via a mirror]. yt-dlp use therefore appears to fall outside those permissions.
- [snippet] US fair use is a case-by-case defence under 17 U.S.C. 107 with four factors [26][27]. It is not a blanket permission.
- [snippet] India's section 52 covers fair dealing for private use and research, criticism or review, and reporting current events [28, secondary]. Reposting a creator's screenshots for general content is not clearly inside that list [inferred].
- [snippet] Instagram may disable accounts that repeatedly infringe [29, secondary].
- [inferred] Lower risk: few screenshots, own-words summary, visible credit and link, and prefer channels that permit reuse. Credit alone does not grant permission.

## Sources
1. https://github.com/yt-dlp/yt-dlp/wiki/EJS
2. https://transcriptfetch.com/blog/yt-dlp-no-supported-javascript-runtime
3. https://ytdlp.org/guides/yt-dlp-docker-js-runtime (third-party site)
4. https://pypi.org/project/yt-dlp-ejs/
5. https://www.rapidseedbox.com/blog/yt-dlp-complete-guide ; https://github.com/yt-dlp/yt-dlp/wiki/Installation
6. https://bastientraverse.com/en/posts/2026-10/uv-yt-dlp/
7. https://github.com/yt-dlp/yt-dlp/wiki/Extractors ; https://github.com/yt-dlp/yt-dlp/wiki/PO-Token-Guide
8. https://pipefetch.com/guides/yt-dlp-sign-in-to-confirm-not-a-bot ; https://www.sparkproxy.io/blog/youtube-sign-in-to-confirm-not-a-bot-proxy
9. https://github.com/yt-dlp/yt-dlp/issues/17456
10. https://github.com/ggml-org/whisper.cpp
11. https://github.locker/ggml-org/whisper.cpp
12. https://huggingface.co/ggerganov/whisper.cpp/tree/main
13. https://github.com/theshivam7/indian-asr-bench
14. https://k2-fsa.github.io/sherpa/onnx/moonshine/models.html
15. https://alphacephei.com/vosk/models
16. https://huggingface.co/ggerganov/whisper.cpp/blob/main/ggml-base-q5_1.bin
17. https://huggingface.co/ggerganov/whisper.cpp/blob/main/ggml-small-q5_1.bin ; size from https://ggml.ai/whisper.cpp/
18. https://huggingface.co/ggml-org/whisper-vad/commit/c5c26827b67dfd053856f92e824e14fdcc123daf
19. https://trac.ffmpeg.org/wiki/Seeking
20. https://ffmpegdownload.com/blog/ffmpeg-trim-video/ (third party, citing 19)
21. https://arxiv.org/html/2504.00072
22. https://scispace.com/authors/lucas-ventura-35o6ecgwcb ; https://www.alphaxiv.org/abs/2504.00072
23. https://arxiv.org/abs/2307.03172
24. https://arxiv.org/html/2310.00785
25. https://web.archive.org/web/20260902121602/https://www.youtube.com/t/terms ; https://archive.md/wjmSl
26. https://www.law.cornell.edu/uscode/text/17/107
27. https://legalclarity.org/17-usc-107-how-courts-determine-fair-use/ ; https://www.copyright.gov/fair-use/
28. https://www.patronaccounting.com/copyright-disclaimer/mumbai
29. https://saidmediagency.com/blog/instagram-copyright-strikes-how-many/

Repo files read: `src/pipeline/stages/extract.py`, `stages/research.py` (`_item_context`, `_primary_notes`), `stages/synthesize.py`, `verify.py`, `intake/channel.py`; `budget.py` constants only. `stages/compose.py` was not read beyond search hits.

## Confidence
- **High:** one tool for all YouTube access; Node as runtime in principle; the repo facts.
- **Medium:** whisper.cpp as the engine; per-part slicing; fast-seek frame extraction.
- **Low:** any speech-to-text speed or accuracy on this phone; screenshot relevance from transcript cues; the part-count numbers; the legal detail.
- No web page was read in full, and nothing ran on the phone. Two children (screenshots, summary) returned thin sourcing, so the orchestrator added the Chapter-Llama, BooookScore, ffmpeg and legal searches and read `verify.py` itself.

## Conflicts
- **First model to benchmark.** The child ranked `base.en-q5_1` first. This report puts multilingual `base-q5_1` first, because one file then covers Hindi and its name was confirmed. The child expects better English from `.en` at equal size, so both stay on the list.
- **Which file is 32.2 MB.** The child attributed it to `ggml-tiny.en-q5_1.bin`; the listing extract seen here shows `ggml-tiny-q5_1.bin`. The table uses the latter.
- **Transcript-picked frames.** The child found no paper support. Chapter-Llama gives partial support, for a different task.
- **`thumbnail=3` picks the sharpest frame** (child). Not adopted: the filter selects a representative frame, not a sharpness winner.
- **Reusing `verify.py` with the transcript as notes** (child, file unread). The code excludes page bodies on purpose, so this is not a drop-in reuse.

## Open threads
1. On-phone smoke test: captions, audio and 720p with Node, plus Python 3.14.
2. On-phone STT benchmark, including self-quantised q4_0. This decides whether hour-long captionless videos need a length cap.
3. Outline quality and timestamp accuracy on the actual free model, over 3 to 5 real videos.
4. Whether the phone uses home Wi-Fi or shared mobile IP, which may change bot-check odds.
5. Read the primary texts for YouTube terms, section 52 and Meta's repeat-infringer policy.
6. Indian-language Whisper fine-tunes, if small multilingual is too weak in Hinglish.

## Sub-questions
1. **yt-dlp on Termux.** Child: researcher. Relevance: decides the one downloader that feeds transcript, audio and frames.
2. **On-device STT.** Child: researcher. Relevance: picks the transcript source for captionless videos; the speed question stays open.
3. **Cheap screenshots.** Child: researcher. Relevance: supplies slide pictures with few vision calls and no whole-video decode.
4. **Ordered summary, terms and copyright.** Child: researcher. Relevance: defines how the transcript becomes an ordered, checked series.

## Agents used
| agent | authored / reused / stock | sub-question | level |
|---|---|---|---|
| deep-researcher | stock | orchestration, recon, gap searches | 0 |
| researcher | stock | yt-dlp on Termux | 1 |
| researcher | stock | on-device STT | 1 |
| researcher | stock | screenshots | 1 |
| researcher | stock | ordered summary, terms, copyright | 1 |
