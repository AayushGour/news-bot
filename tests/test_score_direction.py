"""T430: which way is better comes from the measure's NAME, in code, whatever the model says."""

from __future__ import annotations

import pytest

from pipeline.component_clean import clean_component
from pipeline.components import measure_direction, score_tone


def tone(label, value, unit="%", **extra):
    """The tone a reading draws with, after compose has cleaned it (that reads the direction)."""
    raw = {"type": "readout", "headline": "H", "rows": [{"k": "a", "v": "b"}],
           "reading": {"label": label, "value": value, "unit": unit, **extra}}
    return score_tone(clean_component("readout", raw)["reading"])


@pytest.mark.parametrize("label, want", [
    ("Accuracy", "higher"), ("Pass rate", "higher"), ("Uptime", "higher"), ("Recall", None),
    ("Character loss", "lower"), ("Error rate", "lower"), ("Latency", "lower"), ("Downtime", "lower"),
    ("Hallucination rate", "lower"), ("CVSS score", "lower"), ("Risk score", "lower"),
    ("Known vulnerabilities", "lower"), ("Cost", "lower"),
    ("Error detection accuracy", "higher"), ("Loss recovery success", None),
    ("Accuracy loss", "lower"), ("Vibes", None), ("Score", None), ("", None), (None, None), (5, None),
    ("Zero downtime", None), ("Product recall", None), ("Fewer errors", None), ("Attack accuracy", None),
    ("Prompt injection success", None), ("Terrorism", None),  # whole words only: "error" inside "terror" is nothing
])
def test_the_name_of_the_measure_gives_its_direction(label, want):
    assert measure_direction(label) == want


def test_a_low_accuracy_is_red_and_a_high_one_green():
    assert tone("Accuracy", 41) == "bad" and tone("Accuracy", 95) == "good"


def test_a_low_character_loss_is_green_and_a_high_one_red():
    assert tone("Character loss", 3) == "good" and tone("Character loss", 60) == "bad"


def test_error_rate_and_head_noun_cases():
    assert tone("Error rate", 2) == "good" and tone("Error rate", 60) == "bad"
    assert tone("Error detection accuracy", 95) == "good" and tone("Error detection accuracy", 30) == "bad"
    assert tone("Loss recovery success", 90) == "none"  # not a plain name: neutral, never a guess


def test_the_name_overrides_what_the_model_says():
    assert tone("Accuracy", 41, better="lower") == "bad"
    assert tone("Character loss", 3, better="higher") == "good"


def test_an_unknown_measure_uses_the_models_direction_or_stays_neutral():
    assert tone("Vibes", 41) == "none"
    assert tone("Vibes", 41, better="higher") == "bad"


def test_an_absolute_number_without_a_maximum_stays_neutral():
    assert tone("Accuracy", 41, unit="ms") == "none"
    assert tone("Latency", 120, unit="ms") == "none"
    assert tone("Latency", 20, unit="ms", max=100) == "good"
