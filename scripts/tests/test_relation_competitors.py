"""Synthetic dependency controls for evidence lost during graph or quote selection."""

import json
from pathlib import Path
import re

import pytest

LEXICON = Path(__file__).parent / "fixtures/reading_relation_lexicon_v1.json"
CARGO = (
    "Nadia hauled the drums",
    "nsubj:1:PROPN ROOT:1:VERB:haul det:3:DET dobj:1:NOUN",
)
ROUTE = "det:1:DET nsubj:2:NOUN ROOT:2:VERB:reach dobj:2:PROPN"
MEASURE = (
    "det:1:DET nsubj:4:NOUN prep:1:ADP pobj:2:PROPN "
    "ROOT:4:VERB:weigh nummod:6:NUM dobj:4:NOUN"
)
LOAD = ("The load at Hartwell weighed 360 kilograms", MEASURE)
ANCHOR = "360 kilograms"


@pytest.fixture
def paths(monkeypatch):
    root = Path(__file__).resolve().parents[2]
    for folder in ("services/grader/src", "packages/processor-policy/src", "scripts"):
        monkeypatch.syspath_prepend(str(root / folder))
    import relation_paths

    return relation_paths


def document(paths, text, syntax):
    """One clause with explicit dependency:head:POS[:lemma] annotations."""
    tokens = []
    words = re.finditer(r"\w+|[^\w\s]", text)
    for word, tag in zip(words, syntax.split(), strict=True):
        dep, head, pos, *lemma = tag.split(":")
        tokens.append(
            dict(
                start=word.start(),
                end=word.end(),
                head=int(head),
                dep=dep,
                pos=pos,
                lemma=lemma[0] if lemma else word[0].lower(),
                sent=0,
                extra=[],
            )
        )
    return paths.Document(text, tokens, json.loads(LEXICON.read_bytes())["roles"])


def proof(paths, *extra, load=LOAD):
    lines = [CARGO, ("The drums reached Hartwell", ROUTE), load, *extra]
    return paths.link([document(paths, *line) for line in lines], "Nadia", ANCHOR)


def test_unique_path_with_unrelated_destination(paths):
    result = proof(paths, ("The crates reached Burley", ROUTE))
    assert [edge.line for edge in result.path] == [0, 1, 2]


@pytest.mark.parametrize(
    "competitor",
    [
        (
            "Fred and Felix hauled the drums",
            "nsubj:3:PROPN cc:0:CCONJ conj:0:PROPN ROOT:3:VERB:haul det:5:DET dobj:3:NOUN",
        ),
        (
            "The crates and the cans reached Hartwell",
            "det:1:DET nsubj:5:NOUN cc:1:CCONJ det:4:DET conj:1:NOUN "
            "ROOT:5:VERB:reach dobj:5:PROPN",
        ),
        ("The drums reached Burley", ROUTE),
        ("The load at Hartwell weighed 260 kilograms", MEASURE),
    ],
    ids=["joint-actors", "joint-cargo", "second-destination", "second-value"],
)
def test_competitor_outside_selected_lines(paths, competitor):
    assert proof(paths, competitor) is None


def test_location_cannot_erase_explicit_recipient(paths):
    load = (
        "The load for Felix at Hartwell weighed 360 kilograms",
        "det:1:DET nsubj:6:NOUN prep:1:ADP pobj:2:PROPN prep:1:ADP pobj:4:PROPN "
        "ROOT:6:VERB:weigh nummod:8:NUM dobj:6:NOUN",
    )
    assert proof(paths, load=load) is None


def test_answer_cannot_crop_second_part_of_measurement(paths):
    clause = "The load for Nadia weighed 360 kilograms"
    plain = document(paths, clause, MEASURE)
    assert plain.answer("Nadia", ANCHOR, clause) is not None
    extended = document(
        paths,
        clause + " and 80 grams",
        MEASURE + " cc:6:CCONJ nummod:9:NUM conj:6:NOUN",
    )
    assert extended.answer("Nadia", ANCHOR, clause) is None
    mixed = document(
        paths,
        clause
        + " and weighed 470 kilograms later and the load for Felix weighed 280 kilograms",
        MEASURE + " cc:4:CCONJ conj:4:VERB:weigh nummod:10:NUM dobj:8:NOUN advmod:8:ADV"
        " cc:4:CCONJ det:14:DET nsubj:17:NOUN prep:14:ADP pobj:15:PROPN"
        " conj:4:VERB:weigh nummod:19:NUM dobj:17:NOUN",
    )
    assert mixed.answer("Nadia", ANCHOR, clause) is None


QUESTION = (
    "How much did the load for Nadia weigh?",
    "advmod:1:SCONJ dobj:7:ADJ aux:7:AUX:do det:4:DET nsubj:7:NOUN "
    "prep:4:ADP pobj:5:PROPN ROOT:7:VERB:weigh punct:7:PUNCT",
)


def verdict(paths, question=QUESTION, second_owner=None):
    from relation_proof import verify

    source = [CARGO, ("The drums reached Hartwell", ROUTE), LOAD]
    docs = [document(paths, *line) for line in source]
    quote = "A load for Nadia weighed 360 kilograms"
    syntax = MEASURE + " punct:4:PUNCT"
    answer = document(paths, quote + ".", syntax)
    if second_owner:
        other = document(
            paths, f"A load for {second_owner} weighed 370 kilograms.", syntax
        )
        offset = len(answer.text) + 1
        extra = [
            dict(
                t,
                sent=1,
                head=t["head"] + len(answer.tokens),
                start=t["start"] + offset,
                end=t["end"] + offset,
            )
            for t in other.tokens
        ]
        answer = paths.Document(
            answer.text + " " + other.text, answer.tokens + extra, answer.frames
        )
    observation = ["Nadia", ANCHOR, "measure", "kilogram", "", "360"]
    return verify(
        document(paths, *question),
        docs,
        answer,
        "Nadia",
        [doc.text for doc in docs],
        quote,
        observation,
        observation,
    )["state"]


@pytest.mark.parametrize(
    "question",
    [
        (
            "How much did the load for Nadia not weigh?",
            "advmod:1:SCONJ dobj:8:ADJ aux:8:AUX:do det:4:DET nsubj:8:NOUN "
            "prep:4:ADP pobj:5:PROPN neg:8:PART ROOT:8:VERB:weigh punct:8:PUNCT",
        ),
        (
            "How much did the truck carrying the load for Nadia weigh?",
            "advmod:1:SCONJ dobj:10:ADJ aux:10:AUX:do det:4:DET nsubj:10:NOUN "
            "acl:4:VERB:carry det:7:DET dobj:5:NOUN prep:7:ADP pobj:8:PROPN "
            "ROOT:10:VERB:weigh punct:10:PUNCT",
        ),
    ],
    ids=["negative-question", "different-measured-subject"],
)
def test_measurement_must_answer_the_question(paths, question):
    assert verdict(paths, question) == "insufficient"


def test_another_answer_cannot_contradict_the_selected_quote(paths):
    assert verdict(paths) == "supported"
    assert verdict(paths, second_owner="Felix") == "supported"
    assert verdict(paths, second_owner="Nadia") == "insufficient"


def test_wrong_evidence_path_is_false_support(paths):
    from diagnose_relations import _matrix

    row = dict(expected="linked", path_exact=False, decision={"state": "linked"})
    counts = _matrix([row])
    assert counts["exact"] == 0
    assert counts["wrong_path"] == counts["false_support"] == 1
