"""Synthetic independently annotated identities, without a running parser."""

import json
from dataclasses import replace
from pathlib import Path

import pytest

from edu_grader.reading_multifacts import Fact, compare

pytest.importorskip("scipy")
pytest.importorskip("number_parser")
pytest.importorskip("pint")


def test_ideal_extraction_and_independent_point_order():
    data = Path(__file__).parent / "fixtures/reading_multifacts_v1.json"
    for group in json.loads(data.read_bytes()):
        targets = [Fact(**{k: p[k] for k in Fact.__annotations__}) for p in group["points"]]
        for a in group["answers"]:
            observations = [Fact(**f) for f in a["facts"]]
            result = compare(targets, observations)
            assert [r.state for r in result] == a["states"]
            assert compare(targets[::-1], observations) == result[::-1]
            assert [r.state for r in compare(targets, observations[::-1])] == a["states"]


def test_duplicate_identity_abstains_even_if_exactly_one_number_agrees():
    target = Fact("pilot", "flight", "log", "5 flights")
    rival = replace(target, amount="8 flights")
    assert compare([target], [target, rival])[0].reason == "ambiguous"
    assert all(r.reason == "ambiguous" for r in compare([target, rival], [target]))
    assert compare([target], [replace(target, owner="")])[0].state == "insufficient"
    with pytest.raises(ValueError, match="matrix"):
        compare([target], [target], [[]])
