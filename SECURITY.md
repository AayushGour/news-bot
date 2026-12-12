# Security

## Reporting

This is a personal project. To report a vulnerability, open a private
security advisory on the GitHub repository (Security → Advisories → "Report a
vulnerability"), or contact the maintainer directly. Please do not open a
public issue for anything exploitable.

## Secrets

All credentials live in `.env` (gitignored, never committed): the Telegram
bot token and API hash, the OpenRouter key, the Instagram access token, and
the S3/R2 keys. `.env*` is ignored except `.env.example`, which holds only
placeholder keys — a timestamped `.env.backup-*` once slipped a live token
toward a push, which is why the ignore pattern is the first thing in
`.gitignore`. The Telegram user session lives in `secrets/` (also ignored).

If a secret is ever committed, rotate it immediately — git history keeps it
even after a later deletion.

## Supported versions

Only the current `main` is supported; there are no maintained release
branches.
