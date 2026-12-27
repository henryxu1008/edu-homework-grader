"""Integrity checks for synthetic development contrasts fixed before extraction."""

import hashlib
import json
from collections import Counter
from pathlib import Path

FIXTURE = Path(__file__).parent / "fixtures" / "reading_multifacts_v1.json"
V1_SHA256 = "33459ffe0855fdd149df29d4c5b5d14add51d630f4f8916f3a66552d80021df9"


def test_multifact_development_fixture_is_frozen():
    data = FIXTURE.read_bytes().replace(b"\r\n", b"\n")
    assert hashlib.sha256(data).hexdigest() == V1_SHA256, "Publish changes as a new version"


def test_multifact_contrasts_are_paired_and_cited():
    groups = json.loads(FIXTURE.read_bytes())
    assert len(groups) == len({group["id"] for group in groups}) == 8
    counts = Counter()
    fields = {"owner", "item", "action", "amount"}
    for group in groups:
        points = group["points"]
        assert len(points) == 2
        for point in points:
            assert set(point) == fields | {"lines"}
            lines = point["lines"]
            assert lines and lines == sorted(set(lines))
            assert 1 <= lines[0] <= lines[-1] <= len(group["passage"])
        answers = group["answers"]
        assert len({answer["text"] for answer in answers}) == len(answers) == 6
        by_kind = {answer["kind"]: answer["states"] for answer in answers}
        assert by_kind["standard"] == by_kind["reordered"] == ["supported"] * 2
        assert by_kind["swapped"] == ["conflict"] * 2
        assert by_kind["ambiguous"] == ["insufficient"] * 2
        assert set(by_kind["partial"]) == {"supported", "insufficient"}
        assert by_kind["distractor"] != by_kind["standard"]
        for answer in answers:
            assert len(answer["states"]) == len(points)
            counts.update(answer["states"])
            for fact in answer["facts"]:
                assert set(fact) == fields
                assert all(isinstance(v, str) and v.strip() for v in fact.values())
    assert counts == {"supported": 47, "conflict": 20, "insufficient": 29}
