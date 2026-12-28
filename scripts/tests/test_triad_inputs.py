"""Synthetic tests for full-cohort projection and post-inference history."""

from pathlib import Path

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
    import triad_inputs

    return triad_inputs


@pytest.fixture
def source():
    item = dict(
        id="B01",
        prompt="How many books did each pupil borrow?",
        material="Kai borrowed three books. Val borrowed two.",
        facts=[{}, {}],
        responses=[
            dict(kind="standard", text="Kai three, Val two.", score=1),
            dict(kind="swapped", text="Kai two, Val three.", score=0),
            dict(kind="partial", text="Val two.", score=0.5, supported_index=1),
        ],
    )
    reference = [
        dict(
            index=i,
            id=item["id"],
            kind=a["kind"],
            question=item["prompt"],
            material=item["material"],
            answer=a["text"],
            official_state="ok",
            official_points=[dict(subject="Kai"), dict(subject="Val")],
            expected=([0, 1], [], [1])[i],
            official=([0, 1], [0], [1])[i],
            official_hybrid=[],
            baseline=[],
        )
        for i, a in enumerate(item["responses"])
    ]
    return reference, [item]


def test_only_text_and_index_reach_inference(reader, source):
    rows, audit = reader._project(*source)
    assert len(rows) == len(audit) == 3
    assert all(set(r) == {"index", "question", "material", "answer"} for r in rows)
    assert audit[0]["subjects"] == ["Kai", "Val"]
    assert audit[1]["original_blocked"] == []
    assert audit[2]["original_blocked"] == [1]
    reference, items = source
    reference[0]["official_points"].reverse()
    reference[0]["official"] = []
    reference[2]["expected"] = [0]
    items[0]["responses"][2]["supported_index"] = 0
    new, changed = reader._project(*source)
    assert audit != changed and new == rows
    syntax = dict.fromkeys(rows[0][k] for k in reader.TEXTS)
    assert reader.syntax_coverage(rows, syntax) == {
        "question": 3,
        "answer": 1,
        "material": 3,
        "complete": 1,
    }


@pytest.mark.parametrize(
    "update",
    [
        dict(index=1),
        dict(answer="Different."),
        dict(expected=[1]),
        dict(official=[1, 1]),
        dict(official_hybrid=[2]),
        dict(baseline=[True]),
    ],
)
def test_identity_labels_and_slot_indices_checked(reader, source, update):
    source[0][0].update(update)
    with pytest.raises(ValueError, match="v8"):
        reader._project(*source)


@pytest.fixture
def sample(reader, source):
    rows, audit = reader._project(*source)
    baseline = []
    for i, a in audit.items():
        b = {
            k: a[k] for k in ("id", "kind", "points", "expected", "official", "hybrid")
        }
        original = {str(j): "insufficient" for j in a["original_blocked"]}
        b.update(
            index=i,
            original_blocked=original,
            before=[1] if i == 2 else [],
            blocked={} if i == 2 else original,
        )
        baseline.append(b)
    prior = [dict(previous="insufficient"), dict(previous="insufficient")]
    history = [(rows[i], baseline[i], [], [], prior, []) for i in range(2)]
    previous = [
        dict(
            index=0,
            decisions=[
                dict(
                    group="residual",
                    candidate=True,
                    state="supported",
                    reason="aligned",
                ),
                dict(
                    group="residual",
                    candidate=False,
                    state="insufficient",
                    reason="missing_owner",
                ),
            ],
        ),
        dict(
            index=1,
            decisions=[
                dict(group="swapped", candidate=False, reason="unknown")
                for _ in range(2)
            ],
        ),
    ]
    return rows, audit, baseline, history, previous


def test_distinct_masks_and_no_candidate_promotions(reader, sample):
    reader._attach_history(*sample)
    a, b, c = sample[1].values()
    assert a["v9_blocked"] == a["v11_residual"] == [0, 1]
    assert a["candidates"] == [0] and a["residual"] == [1]
    assert a["hybrid"] == [] and a["reasons"][1] == "missing_owner"
    assert b["swapped"] == [0, 1] and b["residual"] == []
    assert c["original_blocked"] == [1] and c["v9_blocked"] == []
    assert c["v9"] == [1] and c["reasons"] == {}


@pytest.mark.parametrize("error", ["prior", "candidate", "order", "missing", "v9"])
def test_history_join_rejects_misalignment(reader, sample, error):
    _, _, baseline, history, previous = sample
    if error == "prior":
        history[0][4][0]["previous"] = "supported"
    elif error == "candidate":
        previous[0]["decisions"][1]["candidate"] = True
    elif error == "order":
        previous.reverse()
    elif error == "missing":
        previous[0]["decisions"].pop()
    else:
        baseline[2]["before"] = []
    with pytest.raises(ValueError):
        reader._attach_history(*sample)


def test_digest_checked_before_opening_history(reader, tmp_path):
    changed = tmp_path / "relations.zip"
    changed.write_bytes(b"changed")
    with pytest.raises(ValueError, match="digest"):
        reader.load_cohort(None, None, changed)
