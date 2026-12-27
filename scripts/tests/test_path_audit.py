"""Do not mistake a terminal match for a complete path or a grade."""

from copy import deepcopy
from pathlib import Path

import pytest


@pytest.fixture
def audit(monkeypatch):
    root = Path(__file__).resolve().parents[2]
    for name in ("scripts", "services/grader/src", "packages/processor-policy/src"):
        monkeypatch.syspath_prepend(str(root / name))
    import path_audit

    return path_audit


@pytest.fixture
def example():
    steps = [
        dict(line=1, predicate=(2, 3), source=(0, 1), target=(4, 6), ellipsis=False),
        dict(
            line=3, predicate=(19, 20), source=(16, 18), target=(21, 27), ellipsis=True
        ),
    ]
    predicted = [
        dict(s, origin="ellipsis" if s["ellipsis"] else "syntax") for s in steps
    ]
    path = dict(
        steps=predicted, observation=dict(anchor=[21, 23]), context=[dict(line=2)]
    )
    return path, dict(steps=steps, support=[2]), dict(steps=[dict(target=(31, 36))])


@pytest.mark.parametrize(
    "field,value",
    [
        ("source", (1, 2)),
        ("target", (3, 4)),
        ("line", 2),
        ("predicate", (2, 4)),
        ("origin", "ellipsis"),
    ],
)
def test_same_quantity_wrong_step(audit, example, field, value):
    path, gold, rival = example
    assert audit.compare(path, gold, rival)["complete"]
    path["steps"][0][field] = value
    result = audit.compare(path, gold, rival)
    assert result["terminal"] and not result["primary"] and not result["complete"]


def test_context_and_role_order_are_independent_requirements(audit, example):
    path, gold, rival = example
    shortened = deepcopy(path)
    shortened["steps"].pop(0)
    assert not audit.compare(shortened, gold, rival)["primary"]
    path["context"].clear()
    result = audit.compare(path, gold, rival)
    assert result["missing_support"] and result["primary"] and not result["complete"]
    path["context"] = [dict(line=2), dict(line=4)]
    result = audit.compare(path, gold, rival)
    assert result["extra_support"] and not result["complete"]


def test_opposite_owner_and_unmatched_quantity_are_distinct(audit, example):
    path, gold, rival = example
    path["observation"]["anchor"] = [31, 33]
    result = audit.compare(path, gold, rival)
    assert result["rival_terminal"] and not result["terminal"]
    path["observation"]["anchor"] = [50, 52]
    result = audit.compare(path, gold, rival)
    assert not result["rival_terminal"] and not result["terminal"]


def test_source_support_cannot_certify_student_answer(audit):
    rows = [
        ("doc", n, 0, k, "18 bins", answer)
        for n, (k, answer) in enumerate(
            [("swapped", "24 bins"), ("unbound_delta", "18 bins")]
        )
    ]
    records = {("doc", 0): dict(path=dict(observation=dict(anchor=[0, 2])))}
    totals, details = audit.historical(
        rows, {"doc": {"text": "18 bins."}}, records, {("doc", 0): dict(complete=True)}
    )
    assert totals["swapped"] == totals["unbound_delta"]
    assert all(row["anchor_in_quote"] and "candidate" not in row for row in details)
