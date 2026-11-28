# OpenSERP spike (2026-11-28) - throwaway, no src/ changes

Image karust/openserp:0.8.22 (sha256:725317b7...b618f, 211MB, pushed 2026-11-25; ~weekly releases). Run localhost-only, removed after.

## Integration surface today
search.py `searx()` GETs `{SEARXNG_URL}/search` (q, format=json, categories=general,it,news OR engines=github), reads results[url,title,content,popularity,tags], and
classifies outages via `unresponsive_engines` (EnginesBlocked/Retryforever). `news_search()` is a separate Bing News RSS fetch returning the same dict shape.
=> an adapter `openserp(http, base_url, query, limit)` returning the same dict shape (~40 lines) is trivial; the outage classification is the only extra work.

## Comparison (5 queries, 6s spacing, one pass each)
| Engine | results | top5 relevance | latency | errors | notes |
|---|---|---|---|---|---|
| SearXNG (all) | 54-140 | 4 of 5 queries good; Q2 had 1 adult-spam in top5; Q4/Q5 generic but relevant | 0.7-1.6s | brave suspended, ddg CAPTCHA, google news CAPTCHA, bing news parse err (varies) | Today healthy ONLY because bing + "news" category fan out; failures are per-engine |
| OS google | 0 | - | 0-2s | 429 x3, 503 x2 | unusable from this IP (5/5 failed) |
| OS bing | 8 each | 5/5 queries relevant, Q1 all 5 on-topic (X post, 4 articles) | 3.7-5.5s | none | no adult spam on the niche queries |
| OS duckduckgo | 8 each | 5/5 relevant, best of all (Q3 found 45k-lines tweet + aicoder) | 1.2-4.9s | none, no CAPTCHA | surprisingly clean |
| OS mega | 11-18 | relevant, mixes bing/ddg/yandex; a few ad URLs (bing.com/aclk) | ~15s | none | slow (waits for slowest); dedupe needed |
Container RAM: ~150 MiB (idle ~148, after 20 requests 150) - HTTP mode, no Chromium launched for bing/ddg here.

Q1 "Karpathy Claude Civilization map": SearXNG top5 = real news (bing news); OS bing/ddg = X post + 4 articles. Both fine today.
Q2 "...karpathy.ai usaciv": SearXNG had adult spam at #5; OS bing/ddg none; OS ddg returned karpathy.ai directly.
Q3 "...31 sources 45000 lines": all fine; OS ddg best.

## Caveat
One pass, one moment, one IP. SearXNG's failures are intermittent (engines suspend for minutes-hours); today it answered fine, so this does not
reproduce the ~1/day failure. OpenSERP's DDG/Bing worked while SearXNG's DDG was CAPTCHA'd (different request fingerprint) - real signal, but
OpenSERP's google already 429s, and the same IP will eventually be throttled on bing/ddg too under production volume (16+ queries/item).

## Recommendation
YES as an additive FALLBACK source (not a replacement): call OpenSERP bing+ddg only when SearXNG returns empty / EnginesBlocked / too few
non-spam results. Keep SearXNG primary (fast, news/it/github categories, 100+ results, no Chromium). Skip /mega (15s) and google.
Sketch: compose service `openserp` (pinned karust/openserp:0.8.22 by digest, no published port, mem_limit 512m, cmd `serve -a 0.0.0.0 -p 7000`),
env OPENSERP_URL=http://openserp:7000 (optional; unset = disabled), adapter `openserp()` in search.py mapping rank/title/url/snippet -> url/title/content,
applying is_blocked; wire into search_many: on EnginesBlocked or empty merged, query /duckduckgo and /bing sequentially (>=2s spacing).
Size: S-M (~half day: 1 compose service, 1 env, ~50 lines + tests with a fake JSON body). Risks: IP bans (same home IP; stay sequential, low volume),
Chromium RAM if raw-HTTP path is blocked (unmeasured; image bundles browser, expect 300-800MB when it fires), single-maintainer project with weekly
releases (pin digest; MIT), Docker Hub image unaudited (could build from source instead), snippet quality is shorter than SearXNG content.
Cheaper alternative worth weighing first: add Bing/DDG HTML-ish engines tuning or a SearXNG outgoing proxy; or just adding a Bing web RSS like news_search.
