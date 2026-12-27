"""Synthetic dependency arcs only. No captured predictions, weights or answer keys."""

from pathlib import Path

import pytest


@pytest.fixture
def check(monkeypatch):
    root = Path(__file__).resolve().parents[2]
    for folder in ("scripts", "services/grader/src", "packages/processor-policy/src"):
        monkeypatch.syspath_prepend(str(root / folder))
    from event_roles import corroborate

    def run(spec, *fields):
        tokens = []
        words = []
        start = sentence = 0
        for raw in spec.split():
            if raw == "|":
                sentence += 1
                continue
            word, pos, dep, head = raw.split(":")
            words.append(word)
            tokens.append(
                dict(
                    start=start,
                    end=start + len(word),
                    lemma=word.lower(),
                    pos=pos,
                    dep=dep,
                    head=int(head),
                    sent=sentence,
                    extra=[],
                )
            )
            start += len(word) + 1
        return corroborate(" ".join(words), tokens, fields)

    return run


BASE = "Rui:PROPN:nsubj:1 mailed:VERB:ROOT:1 4:NUM:nummod:3 cards:NOUN:dobj:1"
ROLES = ("Rui", "mailed", "4", "cards", "")


def test_transfer_requires_direction_and_coparticipant(check):
    bare = ("Rui", "mailed", "4", "cards", "Kim")
    direct = "Rui:PROPN:nsubj:1 mailed:VERB:ROOT:1 Kim:PROPN:dative:1 4:NUM:nummod:4 cards:NOUN:dobj:1"
    assert check(direct, *bare)
    assert not check(direct, "Kim", "mailed", "4", "cards", "Rui")
    assert not check(direct, *ROLES)
    prep = BASE + " to:ADP:prep:1 Kim:PROPN:pobj:4"
    assert check(prep, *bare)
    assert not check(prep.replace("to:", "from:"), *bare)
    assert not check(prep, *ROLES)
    assert not check(prep.replace("pobj", "dep"), *ROLES)
    assert not check(prep.replace("prep", "obl"), *ROLES)


def test_passive_uses_the_agent(check):
    spec = (
        "4:NUM:nummod:1 cards:NOUN:nsubjpass:3 were:AUX:auxpass:3 mailed:VERB:ROOT:3 "
        "to:ADP:prep:3 Kim:PROPN:pobj:4 by:ADP:agent:3 Rui:PROPN:pobj:6"
    )
    assert check(spec, "Rui", "mailed", "4", "cards", "Kim")
    assert not check(spec, "Kim", "mailed", "4", "cards", "Rui")
    assert not check(spec, "cards", "mailed", "4", "cards", "Kim")
    question = (
        "Were:AUX:auxpass:3 4:NUM:nummod:2 cards:NOUN:nsubjpass:3 mailed:VERB:ROOT:3 "
        "to:ADP:prep:3 Kim:PROPN:pobj:4 by:ADP:agent:3 Rui:PROPN:pobj:6"
    )
    assert not check(question, "Rui", "mailed", "4", "cards", "Kim")


def test_shared_surface_forms_do_not_merge_events(check):
    second = " Kim:PROPN:nsubj:6 mailed:VERB:conj:1 8:NUM:nummod:8 cards:NOUN:dobj:6"
    spec = BASE + " and:CCONJ:cc:1" + second
    assert check(spec, *ROLES)
    assert check(spec, "Kim", "mailed", "8", "cards", "")
    assert not check(spec, "Kim", "mailed", "4", "cards", "")
    assert not check(spec, "Rui", "mailed", "8", "cards", "")
    assert not check(spec.replace("and:", "or:"), *ROLES)


def test_multiple_objects_keep_their_own_quantity(check):
    spec = BASE + " and:CCONJ:cc:3 8:NUM:nummod:6 letters:NOUN:conj:3"
    assert check(spec, *ROLES)
    assert check(spec, "Rui", "mailed", "8", "letters", "")
    assert not check(spec, "Rui", "mailed", "4", "letters", "")
    recipient = spec + " to:ADP:prep:6 Kim:PROPN:pobj:7"
    assert not check(recipient, "Rui", "mailed", "4", "cards", "Kim")


def test_cross_sentence_owner_is_not_a_surface_agent(check):
    spec = "Kim:PROPN:nsubj:1 left:VERB:ROOT:1 | She:PRON:nsubj:3 mailed:VERB:ROOT:3 4:NUM:nummod:5 cards:NOUN:dobj:3"
    assert check(spec, "She", "mailed", "4", "cards", "")
    assert not check(spec, "Kim", "mailed", "4", "cards", "")
    with pytest.raises(ValueError, match="Cross-sentence"):
        check(spec.replace("She:PRON:nsubj:3", "She:PRON:nsubj:1"), *ROLES)


@pytest.mark.parametrize(
    "marker",
    [
        "not:PART:neg:1",
        "?:PUNCT:punct:1",
        "could:AUX:aux:1",
        "if:SCONJ:mark:1",
        "perhaps:ADV:advmod:1",
    ],
)
def test_nonassertions_are_not_witnesses(check, marker):
    assert not check(BASE + " " + marker, *ROLES)


def test_quantity_must_cover_the_entire_expression(check):
    assert check(BASE, *ROLES)
    spec = BASE.replace("4:", "4.5:")
    assert not check(spec, *ROLES)
    assert check(spec, "Rui", "mailed", "4.5", "cards", "")
    compound = (
        "Rui:PROPN:nsubj:1 mailed:VERB:ROOT:1 two:NUM:compound:3 "
        "hundred:NUM:nummod:4 cards:NOUN:dobj:1"
    )
    assert check(compound, "Rui", "mailed", "two hundred", "cards", "")
    assert not check(compound, "Rui", "mailed", "hundred", "cards", "")
    assert not check(BASE.replace("4:", "-4:"), "Rui", "mailed", "-4", "cards", "")


def test_denominator_cannot_be_omitted_or_exchanged(check):
    spec = BASE + " per:ADP:prep:3 hour:NOUN:pobj:4"
    assert check(spec, "Rui", "mailed", "4", "cards", "hour")
    assert not check(spec, *ROLES)
    assert not check(spec, "Rui", "mailed", "4", "hour", "cards")
    assert not check(
        spec.replace("per:", "during:"), "Rui", "mailed", "4", "cards", "hour"
    )
