"""Post-hoc evaluation controls. No archive, parser or model required."""

from copy import deepcopy
from hashlib import sha256
from pathlib import Path

import pytest


@pytest.fixture
def modules(monkeypatch):
    root = Path(__file__).resolve().parents[2]
    for part in (
        "scripts",
        "scripts/tests",
        "apps/api/src",
        "services/grader/src",
        "services/generator/src",
        "packages/processor-policy/src",
    ):
        monkeypatch.syspath_prepend(str(root / part))
    import diagnose_triads
    import test_triad_claims
    import triad_audit

    return triad_audit, diagnose_triads, test_triad_claims


@pytest.mark.parametrize(
    "count,subjects,expected,kind",
    [
        (0, [], [], "unresolved"),
        (0, ["Rui"], [None], "unresolved"),
        (1, ["rui"], [0], "literal"),
        (1, ["Kim"], [None], "unresolved"),
        (2, ["Rui", "Rui"], [None, None], "unresolved"),
        (2, ["Kim", "Rui"], [1, 0], "literal"),
        (2, ["North Kim", "South Rui"], [1, 0], "overlap"),
    ],
)
def test_mapping_requires_distinct_mentions(modules, count, subjects, expected, kind):
    audit, _, examples = modules
    doc = examples.document(audit, examples.PAIR)
    targets = [dict(focus=doc.span([i])) for i in (0, 5)]
    assert audit.mapping(doc, targets[:count], subjects) == (expected, kind)


@pytest.fixture
def predicted(modules):
    audit, replay, e = modules
    question = e.document(audit, "Compare:VERB:ROOT:0 Rui:PROPN:dobj:0")
    source = e.document(audit, e.BASE)
    row = dict(
        index=4, question=question.text, material=source.text, answer=source.text
    )
    syntax = {doc.text: doc.tokens for doc in (question, source)}
    reference, answers = replay._inference([row], syntax, {}, {}, (), {})
    labels = dict(
        subjects=["Rui"],
        group="B",
        kind="standard",
        expected=[0],
        hybrid=[],
        original_blocked=[0],
        v9_blocked=[0],
        v11_residual=[0],
        residual=[0],
        candidates=[],
        swapped=[],
        reasons={0: "unknown"},
    )
    return [row], syntax, {4: labels}, reference, answers


def test_relabel_after_inference_does_not_change_observations(modules, predicted):
    audit, _, _ = modules
    frozen = deepcopy(predicted[3:])
    report, first = audit.evaluate(*predicted)
    assert report["points"]["residual/unknown"]["same_quantity"] == 1
    predicted[2][4]["expected"] = []
    changed, second = audit.evaluate(*predicted)
    assert changed["points"]["zero"]["same_quantity"] == 1
    assert (
        first[0]["decisions"][0]["expected"]
        and not second[0]["decisions"][0]["expected"]
    )
    assert predicted[3:] == frozen


@pytest.mark.parametrize(
    "key",
    [None, "index", "answer_sha256", "source_sha256", "question_sha256", "action"],
)
def test_skipped_and_stale_predictions_are_errors(modules, predicted, key):
    if key is None:
        predicted[-1].clear()
    else:
        predicted[-1][0][key] = "stale"
    with pytest.raises(ValueError, match="Incomplete cohort|Misaligned"):
        modules[0].evaluate(*predicted)


def test_supplement_pins_inputs_and_captured_syntax(modules, tmp_path, monkeypatch):
    _, replay, _ = modules
    rows = [dict(question="Q", material="S", answer="A")]
    path = tmp_path / "missing.json"
    path.write_bytes(b'["A"]')
    existing = {"S": [], "Q": []}
    with pytest.raises(ValueError, match="digest"):
        replay.supplement(tmp_path, rows, existing)
    monkeypatch.setitem(
        replay.PINS, "missing.json", sha256(path.read_bytes()).hexdigest()
    )
    with pytest.raises(ValueError, match="Unexpected parser inputs"):
        replay.supplement(tmp_path, rows, {})
    (tmp_path / "syntax.json").write_bytes(b"changed")
    with pytest.raises(ValueError, match="Syntax digest"):
        replay.supplement(tmp_path, rows, existing)
