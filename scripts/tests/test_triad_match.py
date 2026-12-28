"""Independent text-only assignment and comparison using synthetic dependencies."""

from pathlib import Path

import pytest


@pytest.fixture
def study(monkeypatch):
    root = Path(__file__).resolve().parents[2]
    for path in (
        "scripts",
        "scripts/tests",
        "services/grader/src",
        "packages/processor-policy/src",
    ):
        monkeypatch.syspath_prepend(str(root / path))
    import test_triad_claims as examples
    import triad_claims
    import triad_match

    def doc(spec):
        d = examples.document(triad_claims, spec)
        for t in d.tokens:
            if t["dep"] == "conj" and t["pos"] == "PROPN":
                marker = d.one(t["head"], "cc")
                t["extra"] = [["conj:" + d.tokens[marker]["lemma"], t["head"]]]
            if t["lemma"] == "is":
                t["lemma"] = "be"
        return d

    return triad_match, doc, examples


PAIR = "Compare:VERB:ROOT:0 Rui:PROPN:dobj:0 and:CCONJ:cc:1 Kim:PROPN:conj:1"
SINGLE = "Compare:VERB:ROOT:0 Rui:PROPN:dobj:0"


def _run(study, question, passage, response):
    m, doc, _ = study
    q, source = doc(question), doc(passage)
    prepared = m.prepare(q, source, [], [], (), ())
    trace = m.project(q, source, prepared, doc(response))
    assert trace["action"] == "teacher_review"
    return trace


@pytest.mark.parametrize("swapped", [False, True])
def test_reversed_answer_order_is_not_a_role_swap(study, swapped):
    _, _, e = study
    answer = e.PAIR.replace("Rui", "X").replace("Kim", "Rui").replace("X", "Kim")
    if not swapped:
        answer = answer.replace("4:NUM", "8:NUM").replace(
            "8:NUM:nummod:8", "4:NUM:nummod:8"
        )
    trace = _run(study, PAIR, e.PAIR, answer)
    assert trace["statements_accounted"] and trace["slots_filled"]
    assert [s["answer"] for s in trace["slots"]] == [1, 0]
    expected = "different_quantity" if swapped else "same_quantity"
    assert [s["observation"] for s in trace["slots"]] == [expected, expected]


def test_same_magnitude_with_different_denominator_or_baseline(study):
    m, doc, e = study
    rate = e.BASE + " per:ADP:prep:3 child:NOUN:pobj:4"
    delta = (
        "Hill:PROPN:nsubj:1 is:AUX:ROOT:1 3:NUM:nummod:3 meters:NOUN:npadvmod:4 "
        "above:ADP:prep:1 Lake:PROPN:pobj:4"
    )
    for a, b, expected in (
        (rate, rate.replace("child", "worker"), "different_dimension"),
        (delta, delta.replace("Lake", "Port"), "different_frame"),
        (delta, delta.replace("above", "below"), "different_direction"),
    ):
        source, answer = doc(a), doc(b)
        (left,), (right,) = m.claims(source), m.claims(answer)
        assert left.magnitude == right.magnitude
        assert m.compare(source, left, answer, right) == expected


@pytest.mark.parametrize("side", ["source", "answer"])
def test_equally_plausible_owners_never_resolved_by_amount(study, side):
    _, _, e = study
    rival = e.PAIR.replace("Kim", "Rui")
    source, answer = (rival, e.BASE) if side == "source" else (e.BASE, rival)
    (slot,) = _run(study, SINGLE, source, answer)["slots"]
    assert slot[side] is None and slot["observation"] == "unresolved"


@pytest.mark.parametrize(
    "question", [SINGLE.replace("Rui", "Mo"), PAIR.replace("and:", "or:")]
)
def test_no_owner_or_unresolved_coordination_never_becomes_one_slot(study, question):
    _, _, e = study
    trace = _run(study, question, e.PAIR, e.PAIR)
    assert not trace["slots"]


def test_extra_statement_blocks_local_agreement_but_partial_is_accounted(study):
    _, _, e = study
    partial = _run(study, PAIR, e.PAIR, e.BASE)
    assert partial["statements_accounted"] and not partial["slots_filled"]
    assert [s["observation"] for s in partial["slots"]] == [
        "same_quantity",
        "unresolved",
    ]
    for answer in (
        "",
        e.BASE + " | Mia:PROPN:nsubj:5 left:VERB:ROOT:5",
        e.PAIR.replace("Kim", "Mia"),
    ):
        trace = _run(study, PAIR, e.PAIR, answer)
        assert not trace["statements_accounted"]
        assert all(s["observation"] == "unresolved" for s in trace["slots"])


def test_reversing_a_multiword_name_changes_identity(study):
    question = "Compare:VERB:ROOT:0 Lee:PROPN:compound:2 Kim:PROPN:dobj:0"
    passage = (
        "Lee:PROPN:compound:1 Kim:PROPN:nsubj:2 mailed:VERB:ROOT:2 "
        "4:NUM:nummod:4 cards:NOUN:dobj:2"
    )
    answer = passage.replace("Lee", "Temp").replace("Kim", "Lee").replace("Temp", "Kim")
    assert (
        _run(study, question, passage, passage)["slots"][0]["observation"]
        == "same_quantity"
    )
    assert (
        _run(study, question, passage, answer)["slots"][0]["observation"]
        == "unresolved"
    )


@pytest.mark.parametrize(
    "alternative,expected", [(4, "same_quantity"), (8, "different_quantity")]
)
def test_lexical_probe_requires_joint_verb_sense_without_changing_strict_frame(
    study, alternative, expected
):
    m, doc, e = study
    q = doc(SINGLE.replace("Compare", "Post"))
    source = doc(e.BASE)
    prepared = m.prepare(q, source, [], [], (), ())
    answer = doc(
        e.BASE.replace("mailed", "posted").replace("4:NUM", f"{alternative}:NUM")
    )
    verbs = {"mailed": "post.v.1", "posted": "post.v.1", "post": "post.v.1"}
    slot = m.project(q, source, prepared, answer, verbs)["slots"][0]
    assert (
        slot["lexical_probe"] == expected and slot["observation"] == "different_frame"
    )
    verbs.pop("post")
    assert (
        m.project(q, source, prepared, answer, verbs)["slots"][0]["lexical_probe"]
        == "unresolved"
    )


@pytest.mark.parametrize(
    "operator,level,baseline,expected",
    [
        ("above", "3", "lake", "equal"),
        ("below", "3", "lake", "different"),
        ("above", "7", "lake", "different"),
        ("above", "3", "bank", None),
    ],
)
def test_relative_comparison_requires_question_and_explicit_baseline(
    study, operator, level, baseline, expected
):
    from triad_offsets import probe
    from triad_routes import complete_roles

    _, doc, _ = study
    question = doc(
        "Compare:VERB:ROOT:0 Hill:PROPN:dobj:0 with:ADP:prep:0 lake:NOUN:pobj:2"
    )
    spec = (
        "Hill:PROPN:nsubj:1 sits:VERB:ROOT:1 3:NUM:nummod:3 meters:NOUN:npadvmod:4 "
        "above:ADP:prep:1 lake:NOUN:pobj:4"
    )
    source = doc(spec)
    answer = doc(
        spec.replace("above", operator)
        .replace("3:NUM", level + ":NUM")
        .replace("lake", baseline)
    )
    path = dict(
        steps=[dict(predicate=source.span([1]), target=source.span([2, 5]))],
        observation=dict(anchor=source.span([2])),
    )
    role = dict(frame=0, argument=answer.span([2, 5]), anchor=answer.span([2]))
    frames = list(complete_roles(answer))
    result = probe(question, question.span([1]), source, path, answer, frames, role)
    assert (result["comparison"] if result else None) == expected
    assert not probe(
        doc(SINGLE), question.span([1]), source, path, answer, frames, role
    )
    role["anchor"] = answer.span([3])
    assert not probe(question, question.span([1]), source, path, answer, frames, role)


def test_prepared_claims_must_belong_to_same_source_and_question(study):
    m, doc, e = study
    source, q = doc(e.BASE), doc(SINGLE)
    prepared = m.prepare(q, source, [], [], (), ())
    with pytest.raises(ValueError):
        m.project(q, doc(e.BASE.replace("4:NUM", "7:NUM")), prepared, source)
    with pytest.raises(ValueError):
        m.project(doc(SINGLE.replace("Rui", "Kim")), source, prepared, source)
