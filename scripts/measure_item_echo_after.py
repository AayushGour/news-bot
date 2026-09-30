"""T188 -- measure `item_echo_ratio` on the AFTER arm. LIVE, +N model calls.

`scripts/measure_item_echo.py` (T187) deliberately has no resynthesize arm --
its own docstring names this as "a different task, run once
`synthesize.SYSTEM` has actually changed". This is that task.

Every one of `golden.json`'s 24 cases already carries real `research` notes
(curated once, frozen) alongside the pre-baked `brief` T187 scored. This
script keeps the notes, discards the pre-baked brief, and calls the REAL
`synthesize()` (this repo's, post-T188-edit) against each case's item +
notes to get a freshly generated brief under the NEW `SYSTEM` prompt -- then
scores `item_echo_ratio(new_brief, raw_text)` the same way T187 did, so the
two arms are directly comparable, case by case.

**Model substitution, stated plainly, not hidden in a footnote.** This
sandbox has no `OPENROUTER_API_KEY` and no local Ollama pull of either
pinned model (`qwen3:4b-instruct` cheap / `qwen3.5:9b` good) --
`ollama list` here has only `granite4.1:3b` and three small Qwen3
distillations. `--model` lets the caller point at whichever is available;
default is `granite4.1:3b`. This measures the DIRECTION and MAGNITUDE of the
prompt-driven effect on a substitute model, not the production number --
a different model on the same prompt is one more uncontrolled variable, and
this script does not pretend otherwise.

**The unaffected control, not just the affected group.** `synthesize()`
takes two paths: `intent == "list"` uses `LIST_SYSTEM` (byte-identical
before/after T188, untouched); anything else (`None`/`"news"`) uses `SYSTEM`
(T188's edit). Both groups are freshly generated live here, so both are
subject to ordinary model-call variance -- reporting them side by side is
what lets a reader tell "T188 moved this" apart from "any fresh generation
moves this a bit, prompt aside".

    ./.venv/bin/python scripts/measure_item_echo_after.py
    ./.venv/bin/python scripts/measure_item_echo_after.py --model granite4.1:3b
"""

from __future__ import annotations

import argparse
import asyncio
import json
import statistics
import sys
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from pipeline.config import Settings  # noqa: E402
from pipeline.llm import LLMClient  # noqa: E402
from pipeline.models import Item, Status  # noqa: E402
from pipeline.quality import item_echo_ratio  # noqa: E402
from pipeline.stages.synthesize import synthesize  # noqa: E402

EVAL_DIR = ROOT / "data" / "eval"
GOLDEN_CASES_FILE = EVAL_DIR / "golden.json"

SOURCE_ORDER: tuple[str, ...] = ("channel", "dm")

#: Minimal env `Settings.load()` requires just to construct -- mirrors
#: tests/conftest.py's TEST_ENV (no real credentials, no real Telegram/DB
#: touched: this script never starts the bot, only LLMClient.good()).
BASE_ENV: dict[str, str] = {
    "TELEGRAM_API_ID": "12345",
    "TELEGRAM_API_HASH": "hash",
    "TELEGRAM_BOT_TOKEN": "bot:token",
    "OPERATOR_USER_ID": "424242",
    "CHANNEL_IDS": "-1001526709058",
    "DB_PATH": "/tmp/t188-measure-item-echo-after.db",
}


def load_golden_cases() -> tuple[list[dict], int]:
    data = json.loads(GOLDEN_CASES_FILE.read_text())
    return data["cases"], data["set_version"]


async def resynthesize_all(cases: list[dict], settings: Settings) -> list[dict]:
    rows = []
    async with httpx.AsyncClient(timeout=180) as http:
        llm = LLMClient(settings, http)
        for case in cases:
            fields = dict(case["item"])
            before_brief = fields.get("brief") or ""
            item = Item(status=Status.SYNTHESIZED, **fields)
            error = None
            after_brief = ""
            try:
                result = await synthesize(item, llm, settings)
                after_brief = result["brief"]
            except Exception as exc:  # a live call CAN fail; record, don't crash the sweep
                error = f"{type(exc).__name__}: {exc}"
            rows.append({
                "id": item.id,
                "source": item.source,
                "intent": item.intent or "news",
                "before_ratio": item_echo_ratio(before_brief, item.raw_text),
                "after_ratio": item_echo_ratio(after_brief, item.raw_text) if not error else None,
                "error": error,
            })
            print(f"  id {item.id:3} {item.source:8} intent={item.intent or 'news':5} "
                  + (f"ERROR: {error}" if error else
                     f"before={rows[-1]['before_ratio']:.4f} "
                     f"after={rows[-1]['after_ratio']:.4f}"))
    return rows


def _mean(values: list[float]) -> float:
    return round(statistics.mean(values), 4) if values else 0.0


def _stdev(values: list[float]) -> float:
    return round(statistics.pstdev(values), 4) if len(values) > 1 else 0.0


def print_group(label: str, rows: list[dict], key: str) -> None:
    values = [r[key] for r in rows if r[key] is not None]
    print(f"  {label:24} n={len(values):<3} mean={_mean(values):<8} "
          f"stdev={_stdev(values):<8} min={min(values, default=0.0):<8} "
          f"max={max(values, default=0.0):<8}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--model", default="granite4.1:3b",
                     help="local Ollama model to substitute for model_good "
                          "(default: granite4.1:3b -- see module docstring)")
    args = ap.parse_args()

    if not GOLDEN_CASES_FILE.exists():
        raise SystemExit(f"ERROR: {GOLDEN_CASES_FILE} does not exist.")

    cases, set_version = load_golden_cases()
    env = {**BASE_ENV, "MODEL_GOOD": args.model}
    settings = Settings.load(env=env)

    print("=" * 72)
    print("T188 AFTER arm -- live resynthesize, item_echo_ratio")
    print("=" * 72)
    print(f"  golden set version      {set_version}")
    print(f"  model substituted       {args.model}  (NOT the pinned model_good "
          "-- see module docstring)")
    print(f"  cases                   {len(cases)}")
    print()

    rows = asyncio.run(resynthesize_all(cases, settings))

    errored = [r for r in rows if r["error"]]
    ok = [r for r in rows if not r["error"]]
    print(f"\n{len(ok)}/{len(rows)} resynthesized cleanly"
          + (f" ({len(errored)} errored, excluded below)" if errored else ""))

    print("\n--- BEFORE (pre-baked golden brief, T187's number) ---")
    print_group("ALL", ok, "before_ratio")
    for source in SOURCE_ORDER:
        print_group(source, [r for r in ok if r["source"] == source], "before_ratio")

    print("\n--- AFTER (live resynthesize, this script) ---")
    print_group("ALL", ok, "after_ratio")
    for source in SOURCE_ORDER:
        print_group(source, [r for r in ok if r["source"] == source], "after_ratio")

    print("\n--- AFTER, split by whether T188's edit could even reach this case ---")
    affected = [r for r in ok if r["intent"] != "list"]
    control = [r for r in ok if r["intent"] == "list"]
    print("  affected (SYSTEM/rule 1, T188 touched this path):")
    print_group("  affected before", affected, "before_ratio")
    print_group("  affected after", affected, "after_ratio")
    print("  control (LIST_SYSTEM, byte-identical before/after -- pure model-call variance):")
    print_group("  control before", control, "before_ratio")
    print_group("  control after", control, "after_ratio")

    if errored:
        print("\n--- errors ---")
        for r in errored:
            print(f"  id {r['id']}: {r['error']}")


if __name__ == "__main__":
    main()
