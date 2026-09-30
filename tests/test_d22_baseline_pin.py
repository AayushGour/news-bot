"""T188 AC1: pin D22's baseline against a future edit that WOULD move it.

D22 recorded `golden_current`'s overall `avg_substance_composite` at 39.570
and `golden_listonly`'s at 42.542 -- unrecoverable once T188 lands, because
T188 rewrites `synthesize.SYSTEM` to treat `item.raw_text` as a source rather
than forbidding it as evidence.

Neither `eval_compose.prompt_fingerprint` (hashes `compose.SYSTEM`, plus
`examples.EXAMPLES` under few-shot) nor `eval_research.prompt_fingerprint`
(hashes `PLAN_SYSTEM`/`RELEVANCE_SYSTEM`/`RESEARCH_SYSTEM`/`COVERAGE_SYSTEM`)
ever imports `pipeline.stages.synthesize` -- verified here mechanically, not
just asserted in a task brief. T188's own edit therefore cannot move either
fingerprint or either pinned number. The real risk this file guards against
is a LATER edit that reaches into `compose.py` or `research.py`'s prompts (or
`quality.py`'s scoring) and moves one of these numbers without anyone
noticing -- nothing else in the suite asserts on the exact digit.

Requires the gitignored `data/eval` corpus (`golden.json` +
`golden_current.json` + `golden_listonly.json`) -- copied once per worktree
per the T187/T188 task briefs (`data/eval/*.json` is gitignored; a partial
copy fails other tests spuriously, T158). Skips (does not fail) when absent,
the same pattern `tests/test_integrity.py`'s real-data positive controls use.
"""

from __future__ import annotations

import importlib.util
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "data" / "eval"

#: Precise, not `DATA_DIR.exists()` -- `data/eval/research_golden.json` is
#: git-tracked (force-added past the blanket `data/` gitignore line), so
#: DATA_DIR always exists even in a fresh checkout with none of these three
#: files present. Gating on the actual files this module reads is what makes
#: the skip fire when it should.
_REQUIRED = ("golden.json", "golden_current.json", "golden_listonly.json")

pytestmark = pytest.mark.skipif(
    not all((DATA_DIR / name).exists() for name in _REQUIRED),
    reason="data/eval corpus (golden.json + golden_current.json + "
           "golden_listonly.json) is gitignored and not present",
)

# D22's pinned scores, reproduced to the digit both immediately before and
# immediately after T188's synthesize.SYSTEM edit landed (senior-dev, T188
# return message: `./.venv/bin/python scripts/eval_compose.py --rescore
# golden_current` / `--rescore golden_listonly`, run on 3516eac and again
# post-diff).
PINNED_GOLDEN_CURRENT_OVERALL_COMPOSITE = 39.57
PINNED_GOLDEN_LISTONLY_OVERALL_COMPOSITE = 42.542

# Both prompt_fingerprint()s, measured against the standard `settings`
# fixture (tests/conftest.py's TEST_ENV -- no real env leakage, deterministic
# regardless of the machine this runs on) immediately before T188's
# synthesize.py edit landed, and reconfirmed identical immediately after.
PINNED_COMPOSE_FINGERPRINT = "6debf99df623+fewshot:list"
PINNED_RESEARCH_FINGERPRINT = "5ddbbd1aa637+cheap:qwen3:4b-instruct+good:qwen3.5:9b+temp:0.3"


@pytest.fixture
def eval_compose():
    """Loaded the same way tests/test_eval_compose_rescore.py loads it --
    `scripts/` is not an importable package."""
    spec = importlib.util.spec_from_file_location(
        "eval_compose_under_test_d22pin", ROOT / "scripts" / "eval_compose.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def eval_research():
    spec = importlib.util.spec_from_file_location(
        "eval_research_under_test_d22pin", ROOT / "scripts" / "eval_research.py")
    module = importlib.util.module_from_spec(spec)
    # dataclasses.field() type resolution needs the module registered in
    # sys.modules before exec (same reason tests/test_eval_research.py does
    # this -- CacheStats/RecordedCall are @dataclass).
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _overall_avg_substance_composite(rescore_stdout: str) -> float:
    """Pull `avg_substance_composite` out of the "overall (doc + raw)"
    section specifically -- the same stdout also reports it for "doc only"
    and "raw only", so an unscoped search could silently match the wrong
    section on a golden set whose sections disagree (golden_current's do:
    39.57 / 37.588 / 47.098)."""
    overall = rescore_stdout.split("overall (doc + raw)")[1].split("doc only")[0]
    match = re.search(r"avg_substance_composite\s+([\d.]+)", overall)
    assert match, f"could not find avg_substance_composite in:\n{overall}"
    return float(match.group(1))


def test_compose_prompt_fingerprint_is_pinned(eval_compose, settings):
    """If this ever changes, `compose.SYSTEM` (or `examples.EXAMPLES` under
    few-shot) moved -- and the golden_current/golden_listonly pins below are
    no longer guaranteed reproducible without a fresh `--golden` run."""
    assert eval_compose.prompt_fingerprint(settings) == PINNED_COMPOSE_FINGERPRINT


def test_research_prompt_fingerprint_is_pinned(eval_research, settings):
    """If this ever changes, one of PLAN_SYSTEM/RELEVANCE_SYSTEM/
    RESEARCH_SYSTEM/COVERAGE_SYSTEM moved, or the configured model/temperature
    did."""
    assert eval_research.prompt_fingerprint(settings) == PINNED_RESEARCH_FINGERPRINT


def test_synthesize_module_is_not_imported_by_either_fingerprint(eval_compose, eval_research):
    """Mechanical proof, not just a docstring claim: neither fingerprint
    function's own module ends up with `pipeline.stages.synthesize` in
    `sys.modules` as a result of computing it. A future refactor that made
    either fingerprint depend on synthesize.py (directly or transitively)
    would defeat the "T188 cannot move D22's baseline" argument this whole
    file rests on -- this catches that regardless of whether anyone
    remembers to re-derive it by hand."""
    import inspect

    compose_src = inspect.getsource(eval_compose.prompt_fingerprint)
    research_src = inspect.getsource(eval_research.prompt_fingerprint)
    assert "synthesize" not in compose_src
    assert "synthesize" not in research_src


def test_rescore_reproduces_the_d22_golden_current_baseline_to_the_digit(eval_compose, capsys):
    """`rescore()` never imports `synthesize` -- it scores a pre-baked
    `brief` frozen in `golden.json`'s cases (`load_golden`), so this is a
    regression guard against a FUTURE compose/quality edit reaching this
    pinned baseline unnoticed, not a proof that T188 itself is inert (the
    fingerprint tests above are that proof)."""
    eval_compose.rescore("golden_current")
    out = capsys.readouterr().out
    assert _overall_avg_substance_composite(out) == PINNED_GOLDEN_CURRENT_OVERALL_COMPOSITE


def test_rescore_reproduces_the_d22_golden_listonly_baseline_to_the_digit(eval_compose, capsys):
    eval_compose.rescore("golden_listonly")
    out = capsys.readouterr().out
    assert _overall_avg_substance_composite(out) == PINNED_GOLDEN_LISTONLY_OVERALL_COMPOSITE
