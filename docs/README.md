# Documentation

Start at the root [README](../README.md) for what this is and the quick start.

## Reading order

1. **[setup.md](setup.md)** — first install (Docker/bare host): every credential,
   service, startup check, and the full configuration reference. This is the
   canonical config reference for every deploy mode.
2. **[usage.md](usage.md)** — running it day to day, and fixing what breaks.
3. **[architecture.md](architecture.md)** — why it is shaped this way; the state machine.
4. **[development.md](development.md)** — changing the code, adding a stage or slide
   type, the team process, commit style.

## Deploy modes

- **Phone self-host guide** — `docs/self-host-guide.md` in the separate `news-bot-phone` repo (local: `../news-bot-phone`) — the whole stack on a rooted Android phone
  (Termux + supervisord, free tier); the runtime scripts are in that repo's `platform/`.
- **Phone host setup** — `docs/host-setup.md` in the separate `news-bot-phone` repo (local: `../news-bot-phone`) — preparing the phone
  itself: unlock, root (Magisk), boot persistence, debloat, perf limits.
- The "regular" Docker + launchd deploy lives in [`/deployment`](../deployment); its
  setup steps are in [setup.md](setup.md).

## Reference

- [revision-api.md](revision-api.md) — the agentic Regenerate internals.
- [retention.md](retention.md) — what the cleanup job deletes, and when.
- [themes.md](themes.md) — slide themes and how one is picked.
- [component-slides.md](component-slides.md) — the twelve component slide types (fields, caps, score colour, loop geometry).
- [howto-verify-context-budget-packer.md](howto-verify-context-budget-packer.md),
  [howto-verify-model-config.md](howto-verify-model-config.md) — verification how-tos.
- `design/` — design records (dated); `superpowers/` — the original plan + spec.
