"""Exercise cohort selection and input separation with synthetic records only."""

from copy import deepcopy
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace

import pytest


@pytest.fixture
def reader(monkeypatch):
    root = Path(__file__).resolve().parents[2]
    for name in (
        "scripts",
        "apps/api/src",
        "services/generator/src",
        "services/grader/src",
        "packages/processor-policy/src",
    ):
        monkeypatch.syspath_prepend(str(root / name))
    import path_inputs

    return path_inputs


@pytest.fixture
def sample():
    text = "A drew. B wrote."
    key = sha256(text.encode()).hexdigest()[:10]
    docs = {
        key: dict(id=key, text=text, lines=["A drew.", "B wrote."], question="Who?")
    }
    rows, previous, trace = [], [], []
    for index, material in enumerate([text, "Unrelated.", text]):
        row = dict(
            material=material,
            question="Who?",
            official_points=[dict(subject="B"), dict(subject="A")],
            index=index,
        )
        # Deliberately reverse the extraction's participant guesses.
        left = [
            ["A", "source 0", "count", "", "", "2"],
            ["B", "source 1", "count", "", "", "3"],
        ]
        right = [[e[0], e[1].replace("source", "answer"), *e[2:]] for e in left]
        rows.append((row, {}, left, right, [], []))
        groups = (
            ("unbound_delta", "operation_disagreement")
            if not index
            else ("swapped", "swapped")
        )
        decisions = [
            dict(group="swapped" if index else "residual", reason=g) for g in groups
        ]
        previous.append(dict(index=index, decisions=decisions))
        trace.extend((index, slot, group) for slot, group in enumerate(groups))
    totals = dict(
        all=dict(selected_sources=1, selected_answers=1),
        unbound_delta=dict(points=1),
        operation_disagreement=dict(points=1),
        swapped=dict(points=4),
    )
    return rows, previous, trace, totals, docs


def test_original_subject_order_and_same_document_controls_only(reader, sample):
    key = next(iter(sample[-1]))
    owners, audit = reader._project(*sample)
    assert owners == {key: ("B", "A")}
    assert audit == [
        (key, 0, 0, "unbound_delta", "source 0", "answer 0"),
        (key, 0, 1, "operation_disagreement", "source 1", "answer 1"),
        (key, 2, 0, "swapped", "source 0", "answer 0"),
        (key, 2, 1, "swapped", "source 1", "answer 1"),
    ]
    changed = deepcopy(sample)
    for old in changed[1]:
        for decision in old["decisions"]:
            decision.update(state="conflict", candidate=True)
    assert reader._project(*changed) == (owners, audit)


def test_trace_must_match_all_slots_before_document_filtering(reader, sample):
    trace = sample[2]
    trace[2] = trace[3]
    with pytest.raises(ValueError, match="selection"):
        reader._project(*sample)


@pytest.mark.parametrize("field", ["text", "question", "lines", "id"])
def test_document_identity_requires_full_text_and_question(reader, sample, field):
    doc = next(iter(sample[-1].values()))
    doc[field] = ["Different."] if field == "lines" else "Different."
    with pytest.raises(ValueError, match="blind document"):
        reader._project(*sample)


def test_inconsistent_official_slots_fail(reader, sample):
    sample[0][2][0]["official_points"].reverse()
    with pytest.raises(ValueError, match="subjects"):
        reader._project(*sample)


def test_changed_pilot_fails_before_history_access(reader):
    broken = SimpleNamespace(read_bytes=lambda: b"not the pinned archive")
    with pytest.raises(ValueError, match="digest mismatch"):
        reader.load_inputs(None, None, None, broken, {})
