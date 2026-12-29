"""Independent synthetic cases. No live endpoints or NLP weights required."""

from copy import deepcopy
from pathlib import Path
import pytest


@pytest.fixture
def module(monkeypatch):
    root = Path(__file__).resolve().parents[2]
    for p in (
        "scripts",
        "scripts/tests",
        "services/grader/src",
        "apps/api/src",
        "services/generator/src",
        "packages/processor-policy/src",
    ):
        monkeypatch.syspath_prepend(str(root / p))
    import response_labels

    return response_labels


@pytest.mark.parametrize("kind", ["positive", "swap", "abstain"])
def test_frozen_independent_answers(module, kind):
    scores, traces, qs = module.controls()
    assert len(traces) == 30 and len(qs) == 10
    assert all(t["action"] == "teacher_review" for t in traces)
    n = 0 if kind == "abstain" else 20
    # Freeze the first evaluation and track extra abstentions after review.
    score = scores[kind]
    assert (
        score["initial_predicted"] == score["initial_located"] == score["points"] == n
    )
    assert score["located"] == score["predicted"]
    if n:
        assert score["located"] >= 19 and score["exact"] >= 9
    else:
        assert score["predicted"] == 0 and score["exact"] == 10


@pytest.mark.parametrize(
    "field",
    [
        "owner",
        "number",
        "side",
        "link",
        "id",
        "truncated",
        "predicate",
        "base",
        "direction",
        "duplicate",
    ],
)
def test_raters_must_agree_on_core_evidence(module, field):
    rows = [dict(id=1, question="How much?", answer="Ali won 3.")]
    a = [
        dict(
            id=1,
            claims=[
                dict(
                    owner=[0, 3],
                    number=[8, 9],
                    predicate=[4, 7],
                    base=None,
                    side=0,
                    direction="none",
                    link="explicit",
                )
            ],
        )
    ]
    b = deepcopy(a)
    if field == "truncated":
        b = []
    elif field == "duplicate":
        b[0]["claims"] *= 2
    elif field == "id":
        b[0][field] = True
    else:
        b[0]["claims"][0][field] = dict(
            owner=[0, 2],
            number=[8, 10],
            side=1,
            link="auto",
            predicate=[-1, 0],
            base=[4, 4],
            direction="maybe",
        )[field]
    with pytest.raises(ValueError):
        module.paired(rows, a, b)


def test_unresolved_labels_never_guessed(module):
    rows = [dict(id=1, question="How much?", answer="Ali won 3.")]
    a = [
        dict(
            id=1,
            claims=[
                dict(
                    owner=[0, 3],
                    number=[8, 9],
                    predicate=[4, 7],
                    base=None,
                    side=0,
                    direction="none",
                    link="explicit",
                )
            ],
        )
    ]
    b = deepcopy(a)
    b[0]["claims"][0]["predicate"] = None
    gold, stats = module.paired(rows, a, b)
    assert not stats["agree"].get("predicate")
    c = gold["How much?", "Ali won 3."][0]
    assert c["predicate"] is None
    assert module.match(c, dict(c, number=[8, 10])) == "mismatch"
    assert module.match(c, dict(c, owner=[4, 7])) == "mismatch"
    assert module.match(c, dict(c, side=1)) == "mismatch"


@pytest.mark.parametrize("mutation", ["drop", "rewrite", "new", "index", "length"])
def test_frozen_pass_cannot_gain_new_locations(module, mutation):
    import diagnose_responses as study

    first = dict(index=0, projection=dict(links=[dict(side=1), None]))
    now = deepcopy(first)
    p = now["projection"]
    p["locations"] = deepcopy(p["links"])
    if mutation == "drop":
        p["links"][0] = None
    if mutation == "new":
        p["links"][1] = dict(side=2)
    if mutation == "rewrite":
        p["locations"][0]["side"] = 0
    if mutation == "index":
        now["index"] = 3
    if mutation == "length":
        p["links"].append(None)
    if mutation == "drop":
        study.verify_initial([first], [now])
    else:
        with pytest.raises(ValueError):
            study.verify_initial([first], [now])


@pytest.mark.parametrize(
    "key", ["question_sha256", "answer_sha256", "source_sha256", "action", "index"]
)
def test_no_join_across_versions_or_actions(module, key):
    from response_audit import historical

    q = module.digest("Q")
    row = dict(index=0, question="Q")
    old = dict(
        index=0,
        action="teacher_review",
        question_sha256=q,
        source_sha256="s",
        answer_sha256="a",
    )
    current = dict(
        index=0,
        projection=old,
        alignment=dict(source_sha256="s", action="teacher_review", positions=[]),
    )
    with pytest.raises(ValueError):
        historical(
            [row],
            {q: dict(targets=[])},
            [dict(old, **{key: "changed"})],
            [dict(index=0, decisions=[])],
            [current],
        )


def test_srl_needs_two_independent_spans(module):
    from response_audit import _distinct

    gold = dict(owner=[1, 3], number=[6, 7])
    assert not _distinct(dict(args=[dict(span=[0, 7])]), gold)
    assert not _distinct(dict(args=[dict(span=[0, 5]), dict(span=[4, 8])]), gold)
    assert _distinct(dict(args=[dict(span=[0, 4]), dict(span=[4, 8])]), gold)


def test_archive_pins_checked_before_replay(module, tmp_path):
    import diagnose_responses as study

    (tmp_path / "preflight.json").write_bytes(b"[]")
    with pytest.raises(ValueError, match="digest"):
        study.read_inputs(tmp_path)
