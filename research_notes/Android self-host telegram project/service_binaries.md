# Running searxng, openserp, ollama, minio natively on rooted Android 9 arm64 (Helio P22, 4GB RAM + ~2GB swap, no GPU) — Dec 2026

Scope: each service is normally a Docker image in the user's docker-compose. This note evaluates the realistic *native* (Termux or proot-distro Debian) install path, binary availability, RAM/CPU footprint, and practicality on 4GB. Target hardware: MediaTek Helio P22 = octa-core ARM Cortex-A53 up to ~2GHz, Mali-G72 GPU (no usable compute offload for these workloads), arm64-v8a, Android 9, rooted, 4GB RAM + ~2GB swap.

RAM budget reality: on Android, roughly 40-50% of physical RAM is held by the system, so a 4GB phone yields only **~2-2.5GB usable** ([insiderllm RAM table](https://insiderllm.com/guides/run-llms-old-phones-mobile-inference/)). Swap (~2GB) exists but is slow flash-backed and does not substitute for working RAM under active load.

---

## (1) SearXNG — Python/uwsgi metasearch app

### Takeaway
Practical and the lightest of the four. Installs and runs **directly in Termux** (no proot needed) from source via pip in a venv; the known ARM friction is native compilation of lxml, which Termux's `pkg` handles. No hard RAM figure found, but a Python metasearch app of this class is the smallest footprint here and fits 4GB comfortably.

### Cited Findings
- SearXNG runs directly in Termux with no proot/Debian layer; the published Termux guide does not use proot at all — [jarvisstaraq (SearXNG on Termux, dated Feb 2026)](https://jarvisstaraq.blogspot.com/2025/07/how-to-install-searxng-from-scratch-on.html).
- Install is **git clone + pip editable install inside a Python venv** (not apt). Verbatim steps from that guide:
  - System packages: `pkg install -y git python libxml2 libxslt clang binutils`
  - `python -m venv searxng-pyenv && source searxng-pyenv/bin/activate`
  - `pip install --upgrade pip setuptools wheel pyyaml pybind11`
  - `cd ~/searxng-src && pip install --use-pep517 --no-build-isolation -e .`
  - Run (dev server): `export SEARXNG_SETTINGS_PATH=~/.config/searxng/settings.yml && python searx/webapp.py` → serves on `http://127.0.0.1:8888`
  — [jarvisstaraq](https://jarvisstaraq.blogspot.com/2025/07/how-to-install-searxng-from-scratch-on.html)
- The only build-related caveat the guide gives: "Some Python packages require native compilation" — hence `libxml2 libxslt clang binutils` are installed before pip. No rust/brotli/uwsgi-build errors are reported in the guide — [jarvisstaraq](https://jarvisstaraq.blogspot.com/2025/07/how-to-install-searxng-from-scratch-on.html).
- A noRoot Termux install script/guide also exists, confirming direct-in-Termux is the mainstream path — [LukasSR04/SearXNG-Termux-Android-noRoot](https://github.com/LukasSR04/SearXNG-Termux-Android-noRoot/blob/main/docs/SearxngOnAndroid-noRoot-directlyInTermux.md).
- Lighter alternative Whoogle is a self-hosted, ad-free Google-results proxy (single engine, Flask app) — [benbusby/whoogle-search](https://github.com/benbusby/whoogle-search).

### Inferences
- The `libxml2`/`libxslt` + `clang` requirement is to compile **lxml** from source on ARM (no prebuilt aarch64 wheel on Termux's Python). This is the historical Termux pain point for SearXNG; it is resolved by installing those packages first, as the guide does.
- `python searx/webapp.py` is the Flask/Werkzeug **dev server**, not production uwsgi/granian. For a single-user personal instance on a phone this is acceptable and avoids the extra uwsgi process/memory; it is not hardened for multi-client load.
- Whoogle is lighter than SearXNG (one engine, no aggregation across many engines, simpler Flask app) and would use less RAM, but it only proxies Google and is more likely to be rate-limited/blocked by Google than SearXNG's multi-engine aggregation. If the project needs multi-engine results, SearXNG is the right tool; if it only needs Google, Whoogle trades features for footprint.
- Expected footprint: a single-worker Python metasearch app of this kind typically sits in the low-hundreds-of-MB range (order ~100-250MB), well within the ~2-2.5GB usable budget. Treated as inference, not a measured figure (see Gaps).

### Gaps
- No source gives a **measured RAM figure** for SearXNG on Termux/ARM. The ~100-250MB estimate is inferred from the app class, not cited.
- No measured RAM figure for Whoogle either; "lighter" is a structural inference (single-engine Flask vs multi-engine aggregator), not a cited benchmark.
- Whoogle's own maintenance status in Dec 2026 was not verified in this pass.

---

## (2) OpenSERP (karust/openserp) — Go binary that can drive a browser

### Takeaway
A prebuilt **linux arm64 binary exists** and was verified, so the Go program itself runs natively on arm64 with a tiny footprint. The practical cost is its browser mode (Chrome via CDP), which is heavy and fragile in proot on Android; a "raw" HTTP mode exists that avoids the browser, but engine coverage for raw-only mode is not fully documented.

### Cited Findings
- Prebuilt **linux-arm64** release asset confirmed via the GitHub API (latest = v0.8.22): `openserp-linux-arm64-0.8.22.tgz` at `https://github.com/karust/openserp/releases/download/v0.8.22/openserp-linux-arm64-0.8.22.tgz`. Full asset set is darwin-amd64/arm64, linux-386/amd64/arm64, windows-386/amd64/arm64 — so **no Android-specific target, but the generic linux/arm64 build is present** — [karust/openserp GitHub API /releases/latest](https://api.github.com/repos/karust/openserp/releases/latest).
- OpenSERP has **two engine modes: "browser" and "raw"**. Raw mode uses `tls-client` with Chrome-like TLS fingerprints; browser mode drives Chrome through the Chrome DevTools Protocol (CDP) — [openserp release notes v0.8.6, v0.8.12](https://github.com/karust/openserp/releases).
- Browser mode is **on by default for `/google/*` and `/mega/*`**, "in browser and raw mode" — [openserp release notes v0.8.14](https://github.com/karust/openserp/releases).
- The product does drive a browser: "OpenSERP handles browser automation, multi-engine parsing, and retry logic so you don't have to." Packaging listed as "Docker, Go binary." — [openserp.org](https://openserp.org/).
- Browser recovery/lifecycle text implies the server launches Chrome itself: "if Chrome dies ... the next request relaunches it"; "Proxies are validated before Chrome starts" — [openserp release notes v0.8.19](https://github.com/karust/openserp/releases).
- `block_resources` and `block_trackers` config options exist "to skip heavy subresources in browser mode" — [openserp release notes v0.8.12](https://github.com/karust/openserp/releases).
- UNIX socket support for local-only API access: set `server.host` to `unix:/run/openserp/openserp.sock` — [openserp release notes v0.8.22](https://github.com/karust/openserp/releases).

### Inferences
- The Go binary alone (no browser) is trivially light for arm64 — Go server binaries of this type typically run in tens of MB RSS. The arm64 build downloads and runs in Termux or proot Debian with no compilation needed.
- The real question is Chrome. Headless Chrome/Chromium is the heavy, fragile dependency on Android: it typically needs ~300-500MB+ RAM per instance and `--no-sandbox` in a proot/Android environment (Android's seccomp/namespace restrictions break Chrome's sandbox). Running it under proot-distro Debian is the usual way people get a working Chromium on Android, but it is the single biggest footprint risk in this service.
- If the project can rely on **raw mode** (HTTP + TLS fingerprinting, no Chrome), OpenSERP becomes light and very practical on 4GB. Because browser mode is the default specifically for Google/mega, raw-only operation likely works best for Bing/DuckDuckGo/Yandex/Baidu/Ecosia, with Google being the mode most likely to require the browser to avoid blocking.
- The user's git log already shows an "OpenSERP search fallback" in this project, so OpenSERP is a known/kept component — the native question is whether to ship Chrome with it.

### Gaps
- **How to force raw (browserless) mode for all engines, and whether raw mode reliably returns results for Google without Chrome, is not documented in the pages read.** The docs at `https://openserp.org/docs/` (not fetched) and the repo README are the next place to confirm.
- No official RAM figure for either mode from the project. Chrome footprint figures above are general knowledge, not an OpenSERP-specific citation.
- Whether the linux/arm64 Go binary runs cleanly under Termux's bionic libc vs needing proot glibc was not tested; Go binaries are usually statically linked, so Termux-native is likely, but unverified.

---

## (3) Ollama — local LLM inference, CPU-only on A53

### Takeaway
Runs natively (official arm64 Linux binary + a Termux `pkg install ollama` package both exist), but it is the **least practical service on this hardware**. The Helio P22's Cortex-A53 cores are far weaker than any phone with a published benchmark; expect only a 1B (maybe 3B) Q4 model, at low single-digit tokens/sec, and the model's ~1.3-2GB resident size competes directly with the whole rest of the stack for the ~2-2.5GB usable RAM.

### Cited Findings
- Official arm64 Linux binary exists and is current: `ollama-linux-arm64.tgz`, resolving to GitHub releases **v0.40.21** (`https://github.com/ollama/ollama/releases/latest/download/ollama-linux-arm64.tgz`) — verified via redirect from `https://ollama.com/download/ollama-linux-arm64.tgz` (this session's curl).
- Termux ships a prebuilt Ollama package; the documented path is simply `pkg install ollama`: "This command installs the pre-built Ollama binary, saving you from cloning and building the repository manually." Start with `ollama serve &`, run with `ollama run llama3.2:1b` / `:3b` — [dev.to koolkamalkishor](https://dev.to/koolkamalkishor/running-llama-32-on-android-a-step-by-step-guide-using-ollama-54ig).
- Model sizes / RAM tiers from that guide: `llama3.2:1b` ~1.3GB, "Ideal for low-spec devices with 2GB+ RAM"; `llama3.2:3b` ~2.0GB, "Suitable for devices with 4GB+ RAM"; troubleshooting: "Devices with less than 4GB RAM may struggle with the 3B model" — [dev.to koolkamalkishor](https://dev.to/koolkamalkishor/running-llama-32-on-android-a-step-by-step-guide-using-ollama-54ig).
- Measured phone CPU decode speeds (llama.cpp in Termux; 7B Q4 column, 3B Q4 is author-estimated): Snapdragon 870 (2021 midrange) **1.7 tok/s** (7B) / ~4-5 est. (3B); Tensor G1 / Pixel 6 **~2-3 tok/s** (7B) / ~5-7 est. (3B); Snapdragon 8+ Gen 1 3.5 (7B); Snapdragon 8 Gen 3 6.6 (7B) — [insiderllm](https://insiderllm.com/guides/run-llms-old-phones-mobile-inference/).
- "Quick Answer: a 6GB 2021 phone handles 1B-3B quantized models at **3-6 tok/s** through llama.cpp in Termux or PocketPal AI." Bottom line: "3B models at 5-10 tok/s" on the sweet-spot 8GB phones — [insiderllm](https://insiderllm.com/guides/run-llms-old-phones-mobile-inference/).
- RAM-fit table: "4GB (2019-2020 budget)" → usable model budget "~2GB", fits "0.5B-1B Q4", verdict "**Barely. One-line answers.**"; the useful tier is "6GB+ ... 1B-3B Q4"; "sweet spot is 8GB phones running 3B models" — [insiderllm](https://insiderllm.com/guides/run-llms-old-phones-mobile-inference/).
- Ollama is CPU-focused on Android and does not use the phone GPU/NPU (reader comment, unverified) — [dev.to comments](https://dev.to/koolkamalkishor/running-llama-32-on-android-a-step-by-step-guide-using-ollama-54ig). Consistent with no CUDA/Vulkan path on Mali for Ollama's default build.
- Thermal throttling on phones kicks in "after 5-10 min" of sustained inference — [insiderllm](https://insiderllm.com/guides/run-llms-old-phones-mobile-inference/).

### Inferences
- The Helio P22 is **all Cortex-A53** (in-order cores, NEON only, no the wider SIMD / newer ISA of A76/Tensor G1/Snapdragon 870). Since Snapdragon 870 (A77+A55) manages only 1.7 tok/s on 7B and ~4-5 on 3B, the P22 will be materially slower. Realistic expectation: a 1B Q4 model perhaps ~2-5 tok/s and a 3B Q4 model ~1-3 tok/s (and RAM-tight), i.e. usable only for very short, one-line outputs. This is an extrapolation, not a measured A53 number (see Gaps).
- On 4GB with ~2-2.5GB usable, a 1B Q4 model (~1.3-1.8GB resident during inference) consumes most of the usable RAM by itself. A 3B model (~2GB) does not leave room for the Python app + dashboard + SearXNG + any Chrome. **Ollama cannot realistically run concurrently with the rest of the stack**; it is at best an on-demand process that other services are paused for.
- Install is the easiest of the four (single `pkg install ollama` in Termux, or drop the official arm64 tgz). Feasibility is a performance/RAM problem, not an availability problem.
- No-GPU is confirmed-by-design: there is no Ollama GPU backend for Mali, so all inference is on the A53 CPU — the slow path.

### Gaps
- **No measured tokens/sec for Cortex-A53 / Helio P22 specifically, nor for 0.5B/1.5B models.** All cited numbers are for stronger SoCs; the P22 projection is inferred. The only way to get a real number is to run `ollama run llama3.2:1b --verbose` on the device.
- No measured peak RAM (as opposed to model file size) for Ollama on Android was found; the ~1.3-1.8GB figure is file-size-plus-overhead inference.

---

## (4) MinIO — S3-compatible object store (status changed: effectively unavailable)

### Takeaway
**MinIO is the one to drop/replace.** As of Dec 2025 the open-source edition is archived / in maintenance mode: the official binary CDN (`dl.min.io`) now returns **HTTP 410 Gone** for community builds, the latest GitHub release carries **zero binary assets**, and the web console was removed from Community Edition in mid-2025. It was also comparatively heavy. Replace with Garage (confirmed arm64 musl binary) or SeaweedFS, or — simplest for a single device — a local filesystem store.

### Cited Findings
- `https://dl.min.io/server/minio/release/linux-arm64/minio` returns **HTTP 410 Gone**, body: "The open-source MinIO Server, MinIO Client (mc) and MinIO KES projects are archived and no longer maintained... These files are no longer served from this site. This applies to all community releases and to all hotfix builds for them." — verified this session (curl).
- MinIO's **latest GitHub release** is `RELEASE.2025-10-15T17-29-55Z`, titled "Security/CVE", with **0 downloadable binary assets** — verified this session via [minio/minio GitHub API](https://api.github.com/repos/minio/minio/releases/latest).
- Open-source MinIO "entered maintenance mode in December 2025 — security patches only, no new features." — [syncopio](https://syncopio.com/blog/minio-maintenance-mode/); [alexandre-vazquez](https://alexandre-vazquez.com/minio-maintenance-mode-s3-open-source-alternatives/).
- "June 2025: Removed the web admin console from the Community Edition. Features like bucket configuration, lifecycle policies, and account management became CLI-only—or you could pay for AIStor." — [mattgerega](https://www.mattgerega.com/category/software/open-source/).
- A GitLab Helm chart lists MinIO's "minimum memory requested" as **256Mi** — [custom-gitlab minio README](https://github.com/xinity/custom-gitlab/blob/master/doc/charts/minio/README.md). (MinIO's own "reference hardware" page cites 256GB RAM, but that is the enterprise AIStor single-node SKU, not the community server — [min.io reference-hardware](https://www.min.io/product/reference-hardware).)
- Alternatives recommended by multiple 2026 roundups: "Consider Garage, SeaweedFS, or Ceph RGW" — [syncopio](https://syncopio.com/blog/minio-maintenance-mode/); "SeaweedFS, Garage, Ceph RGW, and RustFS" — [ossalt 2026 guide](https://ossalt.com/guides/aws-s3-minio-garage-seaweedfs-2026).

#### Alternative — Garage (deuxfleurs, Rust)
- Prebuilt **aarch64-unknown-linux-musl** binary is published on the download page (confirmed via page scrape this session) — [garagehq download](https://garagehq.deuxfleurs.fr/download/). Static musl build → should run in Termux or proot without glibc issues.
- Single-node deployment is officially supported: `garage server --single-node --default-bucket`, with the caveat "should not be used in production, as it provides no redundancy" — [garagehq quick-start](https://garagehq.deuxfleurs.fr/documentation/quick-start/).
- For single-node, use `db_engine = "sqlite"`; note "LMDB is not suited for 32-bit platforms" (not an issue on arm64) — [garagehq quick-start](https://garagehq.deuxfleurs.fr/documentation/quick-start/).
- Garage is explicitly designed to "run outside datacenters" on cheap/self-hosted hardware — [garagehq](https://garagehq.deuxfleurs.fr/).

#### Alternative — SeaweedFS (Go)
- "Release 4.53 provides vector binaries for Linux amd64 and **arm64**." S3 API gateway included; positions itself as lighter/faster than MinIO — [seaweedfs/seaweedfs](https://github.com/seaweedfs/seaweedfs).

### Inferences
- Because the official community binary is archived and no longer served, a *new* native arm64 install of MinIO in Dec 2026 means building from Go source (heavy, needs Go toolchain on-device or cross-compile) or extracting a pinned old Docker image layer. Both are dead-end, unsupported paths for a fresh self-host — strong reason not to carry MinIO forward.
- Garage is the best fit for this project: lightweight by design, a ready static arm64 binary, first-class single-node mode, and active maintenance. It is far lighter than MinIO in practice (Rust, minimal background work), though the docs do not publish a hard RAM number (see Gaps).
- Given the user's "keep the codebase simple" preference and a single-device deployment, if the app only needs object put/get for its own use, a **local filesystem store or a tiny S3 shim** is the lightest option of all and avoids running any object-store daemon. Garage/SeaweedFS are the right answer only if genuine S3 API compatibility is required.

### Gaps
- No **measured RAM footprint** for Garage or SeaweedFS on arm64; the cluster/real-world/binary-packages pages state storage requirements but no RAM/CPU minimums — [garagehq real-world cookbook](https://garagehq.deuxfleurs.fr/documentation/cookbook/real-world/). "Lighter than MinIO" is a design/consensus inference, not a cited benchmark on this hardware.
- MinIO community real-world idle RAM (as opposed to the 256Mi Helm request) was not pinned to a hard measured source.

---

## Key question A — Which of the 4 realistically fit alongside a Python app + dashboard on 4GB, and which to drop/replace?

### Takeaway
On ~2-2.5GB usable RAM: **SearXNG fits easily; OpenSERP fits if run in raw/browserless mode (its Chrome mode is the risk); Ollama does not fit concurrently and is marginal even alone; MinIO should be replaced outright (archived + heavy) with Garage or a filesystem store.**

### Cited Findings
- Usable RAM on a 4GB Android phone is only ~2-2.5GB (system holds ~40-50%) — [insiderllm](https://insiderllm.com/guides/run-llms-old-phones-mobile-inference/).
- A 4GB tier "fits 0.5B-1B Q4 — Barely. One-line answers" for LLMs — [insiderllm](https://insiderllm.com/guides/run-llms-old-phones-mobile-inference/).
- MinIO community binaries are archived / no longer served (410 Gone) and the console was removed — [dl.min.io 410 body (this session)](https://dl.min.io/server/minio/release/linux-arm64/minio); [mattgerega](https://www.mattgerega.com/category/software/open-source/).

### Inferences (practicality verdict)
- **SearXNG — KEEP.** Lightest, runs direct in Termux, order ~100-250MB. Comfortably coexists with the Python app/dashboard.
- **OpenSERP — KEEP, but browserless.** The arm64 Go binary is tiny (~tens of MB). Its Chrome/CDP browser mode (~300-500MB + fragile in proot) is what breaks the budget. Configure raw mode where possible; only accept one Chrome instance if a specific engine (Google) demands it, and never run Chrome at the same time as Ollama.
- **Ollama — DROP or make strictly on-demand.** A 1B Q4 model alone eats most of the usable RAM at low single-digit tok/s on A53; it cannot run concurrently with the rest of the stack, and a 3B model won't fit. If the project needs LLM output, prefer a hosted API over local inference on this hardware; if local is required, limit to a 1B Q4 model run only while other services are paused.
- **MinIO — REPLACE.** Unavailable as a supported binary and relatively heavy. Use **Garage** (arm64 musl binary, single-node mode) or SeaweedFS (arm64 binary) for real S3 API, or a **local filesystem/S3 shim** if only the app itself consumes storage — the lightest and simplest option, matching the project's "keep it simple" preference.
- Concurrency rule for the two heavies: Chrome (if OpenSERP browser mode) and Ollama must not run simultaneously; each wants roughly the whole usable-RAM budget on its own.

### Gaps
- Exact combined footprint depends on the Python app + dashboard RAM (not measured here) and on whether OpenSERP can run fully browserless.

## Key question B — Exact download URLs / install commands for arm64 builds

### Takeaway
Three of the four have ready arm64 artifacts (OpenSERP, Ollama, Garage). MinIO no longer does.

### Cited Findings
- **SearXNG** (source, runs in Termux): `pkg install -y git python libxml2 libxslt clang binutils` → `git clone https://github.com/searxng/searxng searxng-src` → venv → `pip install --upgrade pip setuptools wheel pyyaml pybind11` → `cd searxng-src && pip install --use-pep517 --no-build-isolation -e .` — [jarvisstaraq](https://jarvisstaraq.blogspot.com/2025/07/how-to-install-searxng-from-scratch-on.html).
- **OpenSERP** (prebuilt arm64 Go binary, verified): `https://github.com/karust/openserp/releases/download/v0.8.22/openserp-linux-arm64-0.8.22.tgz` — [GitHub API](https://api.github.com/repos/karust/openserp/releases/latest). Browser mode additionally needs a Chrome/Chromium binary on PATH (install in proot Debian; run with `--no-sandbox`).
- **Ollama** (prebuilt arm64, verified): Termux `pkg install ollama`, or official tarball `https://ollama.com/download/ollama-linux-arm64.tgz` (→ GitHub releases v0.40.21) — [dev.to](https://dev.to/koolkamalkishor/running-llama-32-on-android-a-step-by-step-guide-using-ollama-54ig); redirect verified this session.
- **Garage** (prebuilt arm64 musl, replacing MinIO): binaries at `https://garagehq.deuxfleurs.fr/download/` (aarch64-unknown-linux-musl target confirmed on page); run single-node with `garage server --single-node --default-bucket` — [garagehq download](https://garagehq.deuxfleurs.fr/download/); [quick-start](https://garagehq.deuxfleurs.fr/documentation/quick-start/).
- **SeaweedFS** (prebuilt arm64, alt): Linux arm64 binaries from release 4.53+ — [seaweedfs/seaweedfs](https://github.com/seaweedfs/seaweedfs) (releases page for exact asset).
- **MinIO**: no current community binary — `dl.min.io/...linux-arm64/minio` = 410 Gone; latest GitHub release has 0 assets — verified this session.

### Inferences
- OpenSERP, Ollama, and Garage/SeaweedFS are statically/mostly-static builds, so they are likely to run Termux-native (bionic) without proot; if any complains about glibc, run it inside proot-distro Debian. SearXNG's lxml is the only mandatory on-device compile, handled by the `libxml2 libxslt clang` packages.

### Gaps
- Exact Garage/SeaweedFS release version and asset filename for aarch64 were not pinned to a specific tag in this pass (download pages confirm the target exists; grab the current tag's `aarch64`/`arm64` asset at install time).
- Whether each arm64 binary runs under Termux bionic vs requiring proot glibc was not empirically tested.
