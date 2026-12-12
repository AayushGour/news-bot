<!-- Keep PRs small and on one concern. -->

## What & why

<!-- One or two lines: the rule now enforced, not just the file touched. -->

## Checklist

- [ ] Tests added/updated and `pytest` is green (paste output or link CI)
- [ ] `ruff check src tests scripts phone deployment` is clean
- [ ] Docs updated if behaviour or config changed (`docs/`, `README`, `.env.example`)
- [ ] Deploy impact noted (does this change the Docker image or a phone artifact?)
- [ ] No secrets or live tokens in the diff
