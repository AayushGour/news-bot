"""T430 L4: both sides of a `changes` row, and the free claims that are easy to pad, need the source."""

from __future__ import annotations

import pytest

from pipeline.component_clean import clean_component
from pipeline.integrity import _facts, _support_fault, component_faults
from pipeline.stages.compose import settle_components

SOURCE = (
    "1X dropped Expert Mode, where a remote human operator could step in when the robot was stumped, "
    "from the standard NEO experience. Linear now has a dedicated app bot in testing. "
    "iMessage is rolling out. Slack has no bot identity. Slack is rolling out too."
)


def changes(*rows):
    return {"type": "changes", "headline": "What moved",
            "changes": [{"item": i, "before": b, "after": a} for i, b, a in rows]}


def paths(slide, source=SOURCE):
    return [".".join(map(str, p)) for p, _ in component_faults(slide, source)]


def test_a_faithful_paraphrase_survives():
    row = ("Expert Mode", "Remote human stepped in when stumped", "Dropped from standard NEO")
    assert paths(changes(row, row)) == []


def test_an_invented_before_is_caught():
    assert paths(changes(("Linear", "Personal use", "Dedicated app bot in testing"))) == ["changes.0.before"]


def test_a_negating_before_needs_the_source_to_say_it_of_the_item():
    assert "changes.0.before" not in paths(changes(("Slack", "No bot identity", "Rolling out")))
    for before in ("Not supported", "None", "N/A", "Not available"):
        assert "changes.0.before" in paths(changes(("iMessage", before, "Rolling out")))
    # the absence is stated of Slack only: the same words for Linear are invented
    assert "changes.0.before" in paths(changes(("Linear", "No bot identity", "Dedicated app bot")))


def test_an_invented_after_is_caught():
    assert "changes.0.after" in paths(changes(("Linear", "Dedicated app bot", "Team Bots everywhere")))


def test_an_unsupported_row_is_removed_and_the_rest_still_draws():
    rows = [("Linear", "Personal use", "Dedicated app bot in testing"),
            ("Expert Mode", "Remote human stepped in when stumped", "Dropped from standard NEO"),
            ("Slack", "No bot identity", "Rolling out")]
    slides, problems = settle_components(
        [clean_component("changes", changes(*rows), loose=True)], SOURCE, strip_all=True)
    assert not problems and slides[0]["type"] == "changes"
    assert [r["item"] for r in slides[0]["changes"]] == ["Expert Mode", "Slack"]


def test_under_the_minimum_it_becomes_plain_with_only_the_supported_facts():
    raw = changes(("Linear", "Personal use", "Dedicated app bot in testing"),
                  ("iMessage", "Not supported", "Rolling out"))
    slides, _ = settle_components([clean_component("changes", raw, loose=True)], SOURCE, strip_all=True)
    text = " ".join(slides[0]["bullets"])
    assert slides[0]["type"] == "point"
    assert "Dedicated app bot in testing" in text and "Rolling out" in text
    assert "Personal use" not in text and "Not supported" not in text


FAITHFUL = [
    ("stairs", {"stages": [{"name": "A", "detail": "Dedicated app bot in testing"}]}, "stages.0.detail"),
    ("picks", {"picks": [{"name": "Linear", "what": "A dedicated app bot"}]}, "picks.0.what"),
    ("qa", {"pairs": [{"q": "Q", "a": "A remote human could step in when stumped"}]}, "pairs.0.a"),
    ("cycle", {"nodes": [{"name": "A", "detail": "Remote human operator steps in"}]}, "nodes.0.detail"),
    ("roadmap", {"lanes": [{"key": "now", "label": "Now", "items": ["Dedicated app bot in testing"]}]},
     "lanes.0.items.0"),
    ("howto", {"steps": [], "done": "Expert Mode is dropped from standard NEO"}, "done"),
]


@pytest.mark.parametrize("kind, body, path", FAITHFUL)
def test_every_claim_field_is_checked_for_support(kind, body, path):
    good = {"type": kind, "headline": "H", **body}
    assert path not in paths(good)
    pad = "Invites every customer to a free upgrade bundle"
    bad = {"type": kind, "headline": "H", **_with(body, path, pad)}
    assert path in paths(bad)


def _with(body, path, text):
    import copy
    out = copy.deepcopy(body)
    node = out
    parts = [int(p) if p.isdigit() else p for p in path.split(".")]
    for p in parts[:-1]:
        node = node[p]
    node[parts[-1]] = text
    return out


# ------------------------------------------------------------------ false drops on paraphrase

S1=("OpenAI released GPT-5.2 on Tuesday with a longer context window and cheaper cached input. "
"The company says the new model cuts hallucinations by a third in internal tests. "
"Developers can switch by changing the model name in the API call. The older GPT-5 stays available until June. "
"Pricing for cached input drops to ten percent of the normal rate. Enterprise customers get priority access first, "
"while free users will see it rolling out over the next two weeks.")
S2=("To set up two-factor login, open Settings and go to Security. Choose an authenticator app you already use, "
"or install a free one. Scan the QR code shown on screen, then type the six digit code the app displays. "
"Finally, save the recovery codes somewhere safe, because they are the only way back in if you lose your phone.")
S3=("Kubernetes 1.31 removes the in-tree cloud providers and graduates sidecar containers to beta. "
"Cluster admins should upgrade nodes before the control plane is promoted. Teams that rely on the legacy "
"provider must migrate to the external cloud controller manager. The release also speeds up pod startup on large clusters.")
FAITHFUL_ROWS = [  # (source, field, text): paraphrases written the way a model words them
(S1,"qa.a","It cuts hallucinations by about a third in OpenAI's own tests."),
(S1,"qa.a","Yes, the older GPT-5 remains available until June."),
(S1,"qa.a","Just change the model name in your API call."),
(S1,"qa.a","Enterprise customers first; free users over the next two weeks."),
(S1,"picks.what","Longer context and cheaper cached input"),
(S1,"picks.what","Cuts hallucinations by a third"),
(S1,"picks.what","Priority access for enterprise"),
(S1,"stairs.detail","Enterprise gets it first"),
(S1,"stairs.detail","Free users within two weeks"),
(S1,"stairs.detail","GPT-5 kept until June"),
(S1,"roadmap","Rollout to free users"),
(S1,"roadmap","Older GPT-5 retired in June"),
(S1,"roadmap","Priority access for enterprise"),
(S2,"howto.done","Two-factor login is on"),
(S2,"howto.done","You are protected by an authenticator app"),
(S2,"howto.done","Recovery codes saved safely"),
(S2,"howto.do","Open Settings, then Security"),
(S2,"howto.do","Scan the QR code on screen"),
(S2,"howto.do","Enter the six digit code"),
(S2,"howto.do","Save your recovery codes"),
(S2,"cycle.detail","Type the code from the app"),
(S2,"cycle.detail","Keep codes somewhere safe"),
(S3,"picks.what","Sidecar containers go beta"),
(S3,"picks.what","Faster pod startup at scale"),
(S3,"stairs.detail","Upgrade nodes first"),
(S3,"stairs.detail","Then promote the control plane"),
(S3,"stairs.detail","Move to external cloud manager"),
(S3,"qa.a","Teams on the legacy provider must migrate to the external cloud controller manager."),
(S3,"qa.a","Upgrade your nodes before the control plane."),
(S3,"roadmap","Migrate off in-tree providers"),
(S3,"cycle.detail","Nodes upgrade first"),
]


def test_faithful_paraphrases_are_not_dropped():
    """Near-source rewording must pass (a drop rate over 1 in 5 would mean the net is too tight).
    Rewording with synonyms ("made-up answers" for "hallucinations") is judged unsupported: said so
    in the report, not hidden here."""
    dropped = [(f, t) for s, f, t in FAITHFUL_ROWS if _support_fault(t, _facts(s))]
    assert dropped == []
