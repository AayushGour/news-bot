# Pipeline performance — phone deployment

Measured 2026-12-12 from the live DB (`~/news-bot/data/app.db`) and `~/supervisor/log/app.err.log` on the phone. Measurement and analysis only; no production code was changed.

## TL;DR

- **Research (SearXNG + 5 parallel researchers) is the bottleneck.** On the phone in steady state it is about 90% of the time from ingest to rendered (p50 741 s of a 829 s end-to-end). Extract/vision is not the bottleneck there (p50 11 s).
- **Steady-state phone end-to-end (INGESTED to RENDERED): p50 ~14 min (829 s), p90 ~18 min (1106 s), max ~49 min.** This is n=11 channel image posts from 12-12, so treat it as indicative, not statistical.
- **The phone has only processed 38 new items (all `channel`).** There are no phone-era DM link, DM text, DM list or reddit items. Per-scenario numbers for those come from the migrated history, which ran on the previous host (Mac/Docker), not the phone. They are labelled as such below.
- **Reddit: no phone sample (n=0).** The only two reddit items in the DB are both from 12-01 and 12-08, before the phone went live. Details in the Reddit section.
- The vision 2 to 4 thread change cannot be evaluated yet: only 3 items extracted after it, and phone extract is already about 11 s. See the Vision section.

## Method

- **Event timestamp column:** `events.at` (ISO-8601 UTC text). Other columns: `item_id, from_status, to_status, detail`. Timestamps are UTC.
- **Stage duration** = `at` of the transition into a status minus `at` of the item's previous event. The first event of an item is measured against `items.created_at`.
  - extract = ingested to extracted (includes vision for image items)
  - triage = extracted to triaged
  - research = triaged to researched
  - synthesize = researched to synthesized
  - compose = synthesized to composed
  - render = composed to rendered
- **These durations include queue wait**, not just compute. The worker is sequential, so items that arrive in a burst inherit the wait for the items ahead of them. For per-stage compute cost, read the steady-state (12-12) table, where the pipeline was idle between items.
- **End-to-end** = `created_at` to the first `rendered` event. "Clean" means the item has no `failed`, `needs_input` or `dropped` events. The all-items figure includes retry waits and is dominated by outages, so the clean figure is the one to read.
- **Percentiles:** nearest-rank on sorted values (p50, p90). With n<10, p90 is effectively the max.
- **Compose has loops.** `composed to synthesized` is a quality-gate bounce (see Loops). Each compose attempt is counted as its own sample, so the compose n can exceed the item count.
- **Scenario segmentation:**
  - `channel` = `source='channel'`.
  - `reddit` = `source='dm'` and `raw_text` matches `reddit.com` or `redd.it`.
  - `dm_list` = `source='dm'` and `intent='list'`.
  - `dm_link` = `source='dm'` and `raw_text` contains an http(s) URL.
  - `dm_text` = the remaining `source='dm'` items.
  - Image vs text = `raw_media_paths` non-empty or `extracted.image_descriptions` non-empty.
- **Phone era.** The DB was migrated: 1,404 items of history span 2026-09-03 to 2026-12-12. The phone supervisor logs begin 2026-12-11 10:05 IST (04:35 UTC). I treat items created on or after 2026-12-11T04:35Z as phone-era (38 items, ids 1367-1404). Everything earlier ran on the previous host.
- **Vision-change cutoff.** The brief said 20:35 UTC, but the 4-core commit `eac4699` is dated 2026-12-12 20:41 +0530, which is 15:11 UTC, and the DB's last event is 16:39 UTC. I used 15:11 UTC as the cutoff.
- **Excluded:** items with no `events` rows. `needs_input` to X waits are excluded from stage timings because they are human-wait time.

## 1. Phone-era results (real phone data, 38 items, all channel)

### 1a. Steady state (12-12 00:41 UTC onward, n=11, all image posts, no failures)

The pipeline was idle between items, so these numbers are close to the true per-stage cost.

| Stage | n | p50 s | p90 s | max s |
|---|---|---|---|---|
| extract (+vision) | 11 | 11 | 18 | 42 |
| triage | 11 | 8 | 13 | 39 |
| **research** | 11 | **741** | 1013 | 2869 |
| synthesize | 11 | 25 | 84 | 119 |
| compose | 11 | 42 | 78 | 96 |
| render | 11 | 19 | 21 | 25 |
| **End-to-end (INGESTED to RENDERED)** | 11 | **829** | **1106** | 2950 |

Research is about 89% of p50 end-to-end. Approval to published is about 2 to 3 s per item on the phone once approved. The wait in `awaiting_approval` is a human gate, so I do not count it as pipeline time.

### 1b. All phone-era channel items, including the first-day backlog

| Stage | n | p50 s | p90 s | max s |
|---|---|---|---|---|
| extract (image) | 34 | 482 | 6497 | 6511 |
| extract (text) | 4 | 6.5 | 15 | 15 |
| triage (clean) | 19 | 12 | 15909 | 18623 |
| research (clean) | 18 | 572 | 1013 | 18887 |
| synthesize (clean) | 18 | 26 | 119 | 1035 |
| compose (clean) | 18 | 41 | 92 | 660 |
| render (clean) | 18 | 19 | 25 | 706 |
| **End-to-end, clean** | 18 | **1023** | **17934** | 20038 |
| End-to-end, all (incl. retried) | 29 | 17296 | 29921 | 29944 |

The tail here is not steady-state cost. It comes from two events:

1. **First-day backlog (12-11, ids 1367-1379).** Items were queued for up to 6,500 s before extract. This was the initial cut-over catch-up and vision under OpenRouter rate limits.
2. **Triage stall (12-11, ids 1388-1392).** `extracted to triaged` took 11,800 to 18,600 s, and all five items resumed around 00:00 to 00:30 UTC on 12-12. The cause is not determined from the DB or the sampled log. It looks like an upstream LLM outage or a scheduler stall, and it needs a separate look if it recurs.

### 1c. Failures on the phone

- 13 of 38 items (34%) hit `failed`. All 13 failures were `renderer exited 1: ... This installation of Playwright ...` (Playwright does not run on Android). All 13 recovered via `failed to composed` after the Selenium renderer fix, roughly 14,000 to 29,000 s later. That wait is mostly the wait for the fix to be deployed.
- After the fix, steady state shows 0 failures in 11 items.
- The failure rate is therefore not representative of steady state. It reflects the renderer fix, not pipeline reliability.

## 2. Historical per-scenario latency (migrated history, previous host, NOT the phone)

All pre-phone (Sep to 12-11), "clean" items only, so stage numbers are p50 / p90 seconds. This shows scenario shape and relative cost on the old host. It does not predict phone absolute numbers: phone steady-state research (741 s) is slower than the historical channel research p50 (245 s), but the two are not directly comparable because of different search backends and load.

| Scenario | n items (rendered) | extract | triage | research | synthesize | compose | render | **E2E clean p50 / p90** |
|---|---|---|---|---|---|---|---|---|
| Channel post | 899 | 345 / 25783 (img) | 13 / 315 | 245 / 1090 | 27 / 229 | 84 / 310 | 3 / 155 | **1745 s / 37517 s** |
| DM link (non-reddit) | 51 | 70-95 / 4111 | 0.5 / 444 | 178 / 642 | 28 / 161 | 156 / 550 | 2 / 98 | **562 s / 5822 s** |
| DM text / question | 70 | 6 (txt) 118 (img) / 3324 | 0 / 116 | 175 / 987 | 26 / 174 | 78 / 159 | 2.5 / 66 | **680 s / 29162 s** |
| DM list | 10 | 4 / 6685 | 0 / 236 | 187 / 1548 | 7 / 120 | 192 / 1196 | 1.5 / 21 | **376 s / 7748 s** (n small) |
| Reddit link | 1 | 4 events, p50 1125 | n/a | 252 (one sample) | 19 | 96 | 1.4 | **373 s** (n=1) |

Notes:

- Extract for channel posts is high because of the image/vision stage plus burst queueing; the text-only channel p50 is 231 s with the same queue effect, so queueing, not vision alone, drives that number.
- E2E p90 is large everywhere because of backlog bursts, not per-item compute.
- Channel image vs text-only E2E clean p50: 1745 s vs 1800 s. There is no meaningful difference, which again points at queueing rather than vision cost.
- Scenario failure and gate rates (history, fraction of items with at least one event):

| Scenario | items | any `failed` | any `needs_input` | compose-to-synthesize loop |
|---|---|---|---|---|
| Channel | 1216 | 123 (10%) | 31 (3%) | 41 (3%) |
| DM text | 106 | 9 (8%) | 28 (26%) | 8 (8%) |
| DM link | 64 | 2 (3%) | 11 (17%) | 4 (6%) |
| DM list | 16 | 3 (19%) | 4 (25%) | 0 |
| Reddit | 2 | 0 | 2 (100%) | 0 |

Top failure causes across history: `openrouter 404 model unavailable` (44+5), `only 0 or 1 of 5 researchers produced notes` (51 combined), `renderer exited 1` (23), Instagram `Media ID not available` (3), media host tunnel unreachable (2). Approve-to-published p50: channel 504 s, DM text 67 s, DM link 275 s, DM list 246 s (historic, includes upload retries; the phone is about 3 s in the 12-12 sample).

## 3. Reddit links

- **Sample: 2 items, both pre-phone.** Item 1083 (`r/SmallModel`) and item 1299 (`r/cryptorage`). Both were first processed 12-01 and 12-08 on the previous host and got `needs_input` because reddit returned 429 and came back empty. On 12-08 17:12 UTC both were requeued with the note "reddit links now readable (T393)".
- **Item 1083 after the fix:** extract 4 s, triage 0 s, research 252 s, synthesize 20 s, compose 96 s, render 1 s. End-to-end after requeue: **373 s**, published, with the extracted text being the post title only (`Reddit post in r/SmallModel, titled: ...`, no body).
- **Item 1299 after the fix:** extract 4 s, then `triaged to needs_input` again in about 106 s. Extracted text was again title only, so research had too little to work with. Reddit success rate on the extract step is 2 of 2 (title obtained), but only **1 of 2 reached a post (50%)**, versus **49 of 64 non-reddit DM links (77%) published** in history (`needs_input` 17%).
- **Extract latency vs other DM links:** reddit 4 s (n=2, title-only fetch) vs non-reddit DM link p50 70 to 95 s (p90 1350 to 4111 s). Reddit is faster at extract because only a title is fetched, not the page.
- **Phone-specific finding:** no reddit item has been run on the phone. The phone log has one reddit line, `rejected www.reddit.com as irrelevant` from the research stage on 12-11 16:22 UTC. That is a research source rejection for a channel item, not a reddit-link ingest. Whether reddit extraction works from the phone's network (429 behaviour, reddit API credentials in the phone `.env`) is untested. This is the largest gap against the request.

## 4. Vision (image items): before vs after the 2 to 4 thread change

| Window | n | extract p50 s | p90 s | max s |
|---|---|---|---|---|
| Phone steady state, before the change (12-12 00:41 to 15:11 UTC) | 9 | 11 | 18 | 42 |
| After the change (15:11 UTC onward) | 3 | 11 | 18 | 18 |

- n=3 after the change is too small to show an effect, and the pre-change extract was already 9 to 18 s (the 42 s outlier is item 1396).
- The vision chain mostly goes to OpenRouter free models first. The log shows **1,998 "rate-limited on vision" warnings** and **9 rotations to the local `smolvlm`** fallback since 12-11. So the 4-core change only affects the (rare) local fallback path and cannot show in the p50. To measure it, capture `local:smolvlm` invocations specifically (the stage does not store which model served an item).
- Day-one image extract (482 s p50, up to 6511 s) reflects backlog plus rate-limit rotation, not the thread count.

## 5. Bottlenecks and what to do

1. **Research: about 740 s p50 on the phone, 89% of end-to-end.** Evidence of fragility: 35 SearXNG warnings (engines unavailable, unreachable), and 51 `only N of 5 researchers produced notes` failures in history. It is the first place to look for speed: fewer than 5 researchers, a time cap on the stage, or a faster SearXNG engine set. Even a 2x gain there takes steady-state end-to-end from about 14 min to about 8 min.
2. **Vision/extract:** not a steady-state cost (11 s p50) but dominates the tail after rate-limit rotation or backlog.
3. **Compose gate loops:** 3 to 8% of items bounce `composed to synthesized` at least once, and the 12-11 item 1379 looped 5 times. Each loop costs about 40 to 60 s.
4. **Tail events, not per-item cost:** the triage stall (see 1b) and first-day backlog dominate p90, so p90 on the phone is not a steady-state figure.

## 6. Data limitations

- **n is small.** Phone-era = 38 items, all `channel`; steady state = 11. There are zero phone-era DM link, DM text, DM list or reddit items, so those scenarios have only previous-host history.
- **History is not phone data.** Sections 2 and 3's non-phone numbers ran on the previous host and only indicate scenario shape.
- **Stage durations include queue wait**, because events record only transitions, not stage start. True compute time is only clean in the idle steady-state window.
- **No model attribution** per item for vision or LLM roles, so rate-limit rotations cannot be tied to a specific item's latency.
- **Vision before/after is not measurable yet** (n=3 after). Re-run the same query after a few dozen image items.
- **Reddit on the phone is untested.** Recommend sending 3 to 5 reddit links to the bot and re-running this report.
- The cutoff in the brief (20:35 UTC) did not match the commit time (15:11 UTC); I used the commit time.
