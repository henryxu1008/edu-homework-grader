"""Counterfactuals with hand-labelled syntax and an overconfident semantic reviewer."""

import re

import pytest

from edu_grader.reading_multifact_extraction import evaluate, extract
from edu_grader.reading_multifact_review import Target, propose
from edu_grader.reading_multifacts import Fact

QUESTION = "How many parcels did Dora and Hugo each pack?"
QUESTION_TREE = (
    "ADV/advmod/1/how ADJ/amod/2/many NOUN/dobj/8/parcel AUX/aux/8/do "
    "PROPN/nsubj/8/Dora CCONJ/cc/4/and PROPN/conj/4/Hugo DET/npadvmod/8/each "
    "VERB/ROOT/8/pack PUNCT/punct/8/?"
)
DORA = "PROPN/nsubj/1/Dora VERB/ROOT/1/pack NUM/nummod/3/7 NOUN/dobj/1/parcel"
PERIOD = " PUNCT/punct/1/."


def _tokens(text, tree):
    tokens = []
    for match, arc in zip(re.finditer(r"\w+|[.?]", text), tree.split(), strict=True):
        pos, dep, head, lemma = arc.split("/")
        tokens.append(
            dict(
                start=match.start(),
                end=match.end(),
                lemma=lemma,
                pos=pos,
                dep=dep,
                head=int(head),
                sent=0,
                extra=[],
            )
        )
    return tokens


@pytest.mark.parametrize("route", ["evaluate", "propose"])
@pytest.mark.parametrize(
    ("answer", "tree", "expected"),
    [
        (
            "Dora packed 7 parcels.",
            DORA + PERIOD,
            ("supported", "insufficient"),
        ),
        (
            "Dora packed 7 parcels and Hugo packed 11 parcels.",
            DORA + " CCONJ/cc/1/and PROPN/nsubj/6/Hugo VERB/conj/1/pack "
            "NUM/nummod/8/11 NOUN/dobj/6/parcel" + PERIOD,
            ("supported", "supported"),
        ),
        (
            "Dora packed 11 parcels and Hugo packed 7 parcels.",
            "PROPN/nsubj/1/Dora VERB/ROOT/1/pack NUM/nummod/3/11 NOUN/dobj/1/parcel "
            "CCONJ/cc/1/and PROPN/nsubj/6/Hugo VERB/conj/1/pack "
            "NUM/nummod/8/7 NOUN/dobj/6/parcel" + PERIOD,
            ("conflict", "conflict"),
        ),
        (
            "Dora weighed 7 parcels.",
            "PROPN/nsubj/1/Dora VERB/ROOT/1/weigh NUM/nummod/3/7 NOUN/dobj/1/parcel" + PERIOD,
            ("insufficient", "insufficient"),
        ),
        (
            "Lou packed 7 parcels for Dora.",
            "PROPN/nsubj/1/Lou VERB/ROOT/1/pack NUM/nummod/3/7 NOUN/dobj/1/parcel "
            "ADP/prep/1/for PROPN/pobj/4/Dora" + PERIOD,
            ("insufficient", "insufficient"),
        ),
        (
            "Dora packed 7 parcels per child.",
            DORA + " ADP/prep/1/per NOUN/pobj/4/child" + PERIOD,
            ("insufficient", "insufficient"),
        ),
        (
            "Dora packed 7 parcel labels.",
            "PROPN/nsubj/1/Dora VERB/ROOT/1/pack NUM/nummod/4/7 "
            "NOUN/compound/4/parcel NOUN/dobj/1/label" + PERIOD,
            ("insufficient", "insufficient"),
        ),
    ],
    ids=["partial", "complete", "swapped", "predicate", "beneficiary", "denominator", "head"],
)
def test_identity_precedes_quantity(route, answer, tree, expected):
    pytest.importorskip("scipy.optimize")
    pytest.importorskip("number_parser")
    pytest.importorskip("pint")
    syntax = {
        QUESTION: _tokens(QUESTION, QUESTION_TREE),
        "Dora packed 7 parcels.": _tokens("Dora packed 7 parcels.", DORA + PERIOD),
        "Hugo packed 11 parcels.": _tokens(
            "Hugo packed 11 parcels.",
            "PROPN/nsubj/1/Hugo VERB/ROOT/1/pack NUM/nummod/3/11 NOUN/dobj/1/parcel" + PERIOD,
        ),
    }
    syntax[answer] = _tokens(answer, tree)
    if route == "evaluate":
        targets = [
            Fact("Dora", "parcel", "pack", "7 parcels"),
            Fact("Hugo", "parcel", "pack", "11 parcels"),
        ]
        obs = extract(answer, syntax[answer], enhanced=False)
        states = tuple(v.state for v in evaluate(targets, obs, [(), ()]))
    else:
        pytest.importorskip("networkx")
        candidates = [
            Target("Dora", "7 parcels", ("Dora packed 7 parcels.",), True),
            Target("Hugo", "11 parcels", ("Hugo packed 11 parcels.",), True),
        ]
        _, decisions = propose(QUESTION, answer, candidates, syntax, enhanced=False)
        states = tuple(d.verdict.state for d in decisions)
    assert states == expected


@pytest.mark.parametrize("material, expected", [("milk", "supported"), ("juice", "insufficient")])
def test_short_measurement_anchor_cannot_hide_a_changed_material(material, expected):
    pytest.importorskip("scipy.optimize")
    pytest.importorskip("networkx")
    pytest.importorskip("number_parser")
    pytest.importorskip("pint")
    question = "How much milk did Dora and Hugo each pack?"
    syntax = {
        question: _tokens(
            question,
            "ADV/advmod/1/how ADJ/amod/2/much NOUN/dobj/8/milk AUX/aux/8/do "
            "PROPN/nsubj/8/Dora CCONJ/cc/4/and PROPN/conj/4/Hugo DET/npadvmod/8/each "
            "VERB/ROOT/8/pack PUNCT/punct/8/?",
        )
    }

    def statement(owner, count, noun):
        text = f"{owner} packed {count} liters of {noun}."
        syntax[text] = _tokens(
            text,
            f"PROPN/nsubj/1/{owner} VERB/ROOT/1/pack NUM/nummod/3/{count} "
            f"NOUN/dobj/1/liter ADP/prep/3/of NOUN/pobj/4/{noun}" + PERIOD,
        )
        return text

    answer = statement("Dora", 7, material)
    targets = [
        Target("Dora", "7 liters", (statement("Dora", 7, "milk"),), True, answer),
        Target("Hugo", "11 liters", (statement("Hugo", 11, "milk"),), True, answer),
    ]
    _, decisions = propose(question, answer, targets, syntax, enhanced=False)
    assert tuple(d.verdict.state for d in decisions) == (expected, "insufficient")


def test_rate_remnant_needs_the_entire_shared_prefix():
    pytest.importorskip("number_parser")
    pytest.importorskip("pint")
    from edu_grader.reading_multifact_review import _quoted

    answer = "Every minute Dora packed 7 liters and Hugo 11."
    tokens = _tokens(
        answer,
        "DET/det/1/every NOUN/npadvmod/3/minute PROPN/nsubj/3/Dora VERB/ROOT/3/pack "
        "NUM/nummod/5/7 NOUN/dobj/3/liter CCONJ/cc/5/and PROPN/compound/8/Hugo "
        "NUM/conj/5/11 PUNCT/punct/3/.",
    )
    first, second = extract(answer, tokens, enhanced=False)
    assert second.fact.amount == "11 liters per minute"
    assert second.fact.owner == "hugo"
    assert answer[slice(*second.quantity)] == "11"
    assert first.span[1] < second.span[0]
    assert _quoted(answer, answer, second)
    assert not _quoted(answer, answer[6:], second)
    assert not _quoted(answer, "Hugo 11.", second)


def test_compound_cardinal_uses_full_span_before_binding_measurement():
    pytest.importorskip("number_parser")
    pytest.importorskip("pint")
    pytest.importorskip("scipy.optimize")
    from edu_grader.reading_multifact_review import _quoted

    text = "Tess moved three hundred and forty parcels and Leo moved twenty six parcels."
    tokens = _tokens(
        text,
        "PROPN/nsubj/1/Tess VERB/ROOT/1/move NUM/compound/3/three NUM/nummod/6/hundred "
        "CCONJ/cc/3/and NUM/conj/3/forty NOUN/dobj/1/parcel CCONJ/cc/1/and "
        "PROPN/nsubj/9/Leo VERB/conj/1/move NUM/compound/11/twenty NUM/nummod/12/six "
        "NOUN/dobj/9/parcel PUNCT/punct/9/.",
    )
    obs = extract(text, tokens, enhanced=False)
    assert [text[slice(*o.quantity)] for o in obs] == ["three hundred and forty", "twenty six"]
    assert not _quoted(text, "forty parcels", obs[0])
    targets = [
        Fact("Leo", "parcel", "move", "26 parcels"),
        Fact("Tess", "parcel", "move", "340 parcels"),
    ]
    assert [v.observation for v in evaluate(targets, obs, [(), ()])] == [1, 0]
    assert all(v.state == "supported" for v in evaluate(targets, obs, [(), ()]))
    # The same words attached to separate heads are not a single amount.
    tokens[2]["head"] = 1
    assert [o.fact.owner for o in extract(text, tokens, enhanced=False)] == ["leo"]


def test_coordinated_numbers_are_not_a_compound_cardinal():
    pytest.importorskip("number_parser")
    pytest.importorskip("pint")
    text = "Tess moved twenty and one parcels."
    tokens = _tokens(
        text,
        "PROPN/nsubj/1/Tess VERB/ROOT/1/move NUM/nummod/5/twenty CCONJ/cc/2/and "
        "NUM/conj/2/one NOUN/dobj/1/parcel" + PERIOD,
    )
    assert extract(text, tokens, enhanced=False) == []
