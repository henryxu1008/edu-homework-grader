"""Synthetic offline attachment checks, independent of parser weights."""

import pytest

from edu_grader.reading_multifact_links import aliases, grounded


@pytest.fixture
def evidence():
    pytest.importorskip("networkx")
    syntax = {}

    def line(spec):
        words = []
        tokens = []
        start = 0
        for raw in spec.split():
            word, pos, dep, head, *lemma = raw.split(":")
            words.append(word)
            tokens.append(
                dict(
                    start=start,
                    end=start + len(word),
                    lemma=lemma[0] if lemma else word.lower(),
                    pos=pos,
                    dep=dep,
                    head=int(head),
                    sent=0,
                    extra=[],
                )
            )
            start += len(word) + 1
        text = " ".join(words)
        syntax[text] = tokens
        return text

    return syntax, line


def test_only_the_literal_scoped_quantity_can_ground_its_owner(evidence):
    syntax, line = evidence
    text = line(
        "Kia:PROPN:nsubj:1 read:VERB:ROOT:1 12:NUM:nummod:3 books:NOUN:dobj:1 "
        "and:CCONJ:cc:1 Ava:PROPN:nsubj:6 read:VERB:conj:1 7:NUM:nummod:8 books:NOUN:dobj:6"
    )
    assert grounded("Kia", "12 books", (text,), syntax, rivals=("Ava",)) == (0,)
    assert grounded("Kia", "2 books", (text,), syntax) == ()
    assert grounded("Kia", "7 books", (text,), syntax, rivals=("Ava",)) == ()
    assert grounded("Ava", "7 books", (text,), syntax, rivals=("Kia",)) == (0,)
    assert grounded("Kia", "12 books", ("uncited",), syntax) == ()


def test_only_cited_bridges_may_connect_an_owner(evidence):
    syntax, line = evidence
    order = line(
        "Zia:PROPN:nsubj:1 chose:VERB:ROOT:1 poppies:NOUN:dobj:1:poppy "
        "and:CCONJ:cc:1 Lex:PROPN:nsubj:5 chose:VERB:conj:1 lilies:NOUN:dobj:5:lily"
    )
    transfer = line(
        "Poppies:NOUN:nsubj:1:poppy filled:VERB:ROOT:1 violet:ADJ:amod:3 jars:NOUN:dobj:1:jar "
        "and:CCONJ:cc:1 lilies:NOUN:nsubj:6:lily filled:VERB:conj:1 white:ADJ:amod:8 jars:NOUN:dobj:6:jar"
    )
    amount = line(
        "Each:DET:det:2 violet:ADJ:amod:2 jar:NOUN:nsubj:3 held:VERB:ROOT:3 6:NUM:nummod:5 stems:NOUN:dobj:3"
    )
    refs = (amount, order, transfer)
    assert grounded("Zia", "6 stems", refs, syntax, rivals=("Lex",)) == (1, 2, 0)
    assert grounded("Lex", "6 stems", refs, syntax, rivals=("Zia",)) == ()
    assert grounded("Zia", "6 stems", (order, amount), syntax, rivals=("Lex",)) == ()
    assert grounded("Zia", "6 stems", refs + (amount,), syntax) == ()


def test_ambiguous_entities_or_shared_measurements_do_not_connect(evidence):
    syntax, line = evidence
    amount = line(
        "Each:DET:det:1 crate:NOUN:nsubj:2 held:VERB:ROOT:2 13:NUM:nummod:4 tins:NOUN:dobj:2"
    )
    first = line("Kai:PROPN:nsubj:1 used:VERB:ROOT:1 a:DET:det:3 crate:NOUN:dobj:1")
    second = line("Lex:PROPN:nsubj:1 used:VERB:ROOT:1 a:DET:det:3 crate:NOUN:dobj:1")
    assert grounded("Kai", "13 tins", (first, second, amount), syntax, rivals=("Lex",)) == ()
    unrelated = line("Kai:PROPN:nsubj:1 held:VERB:ROOT:1 13:NUM:nummod:3 tins:NOUN:dobj:1")
    assert grounded("Kai", "Each crate", (unrelated, amount), syntax) == ()
    joint = line(
        "Kai:PROPN:nsubj:3 and:CCONJ:cc:0 Lex:PROPN:conj:0 used:VERB:ROOT:3 crates:NOUN:dobj:3:crate"
    )
    assert grounded("Kai", "13 tins", (joint, amount), syntax) == ()


def test_competing_owner_paths_prevent_binding(evidence):
    syntax, line = evidence
    first = line("Aya:PROPN:nsubj:1 painted:VERB:ROOT:1 drums:NOUN:dobj:1:drum")
    second = line("May:PROPN:nsubj:1 made:VERB:ROOT:1 ribbons:NOUN:dobj:1:ribbon")
    end = line(
        "Drums:NOUN:nsubj:1:drum needed:VERB:ROOT:1 5:NUM:nummod:3 clips:NOUN:dobj:1 for:ADP:prep:1 ribbons:NOUN:pobj:4:ribbon"
    )
    assert grounded("Aya", "5 clips", (first, second, end), syntax, rivals=("May",)) == ()


def test_embedded_actor_cannot_donate_their_count_to_the_speaker(evidence):
    syntax, line = evidence
    text = line(
        "Sue:PROPN:nsubj:1 said:VERB:ROOT:1 Ava:PROPN:nsubj:3 collected:VERB:ccomp:1 "
        "15:NUM:nummod:5 tickets:NOUN:dobj:3"
    )
    assert not grounded("Sue", "15 tickets", (text,), syntax)


@pytest.mark.parametrize("relation", ["after", "opposite", "near"])
def test_same_noun_with_a_different_relation_is_not_a_bridge(evidence, relation):
    syntax, line = evidence
    start = line("Kim:PROPN:nsubj:1 arrived:VERB:ROOT:1 before:ADP:prep:1 dinner:NOUN:pobj:2")
    end = line(
        f"The:DET:det:1 guest:NOUN:nsubj:4 {relation}:ADP:prep:1 dinner:NOUN:pobj:2 "
        "received:VERB:ROOT:4 6:NUM:nummod:6 cards:NOUN:dobj:4"
    )
    assert not grounded("Kim", "6 cards", (start, end), syntax)


def test_definitions_keep_their_restrictive_location_and_action(evidence):
    syntax, line = evidence
    role = line(
        "Mae:PROPN:nsubj:1 was:AUX:ROOT:1:be the:DET:det:4 only:ADJ:amod:4 pilot:NOUN:attr:1 "
        "assigned:VERB:acl:4:assign to:ADP:prep:5 Helsinki:PROPN:pobj:6"
    )
    end = line(
        "The:DET:det:1 pilot:NOUN:nsubj:5 assigned:VERB:acl:1:assign to:ADP:prep:2 Helsinki:PROPN:pobj:3 "
        "flew:VERB:ROOT:5 8:NUM:nummod:7 hours:NOUN:dobj:5"
    )
    assert aliases("Mae", (role, end), syntax) == ("helsinki pilot",)
    assert grounded("Mae", "8 hours", (role, end), syntax) == (0, 1)
    rival = line(
        "Liv:PROPN:nsubj:1 was:AUX:ROOT:1:be the:DET:det:4 only:ADJ:amod:4 pilot:NOUN:attr:1 "
        "assigned:VERB:acl:4:assign to:ADP:prep:5 Helsinki:PROPN:pobj:6"
    )
    assert not aliases("Mae", (role, rival), syntax, rivals=("Liv",))
    different = line(
        "The:DET:det:1 pilot:NOUN:nsubj:5 transferred:VERB:acl:1 from:ADP:prep:2 Helsinki:PROPN:pobj:3 "
        "flew:VERB:ROOT:5 8:NUM:nummod:7 hours:NOUN:dobj:5"
    )
    assert not grounded("Mae", "8 hours", (role, different), syntax)


def test_no_identity_from_ordinary_actions_or_negation(evidence):
    syntax, line = evidence
    action = line("Kim:PROPN:nsubj:1 met:VERB:ROOT:1 the:DET:det:3 skipper:NOUN:dobj:1")
    denied = line(
        "Kim:PROPN:nsubj:1 was:AUX:ROOT:1:be not:PART:neg:1 the:DET:det:4 skipper:NOUN:attr:1"
    )
    appos = line(
        "Kim:PROPN:nsubj:4 the:DET:det:3 lead:ADJ:amod:3 skipper:NOUN:appos:0 left:VERB:ROOT:4"
    )
    assert aliases("Kim", (action, denied), syntax) == ()
    assert aliases("Kim", (appos,), syntax) == ("lead skipper",)
    assert not aliases("Kim", (appos,), syntax, rivals=("lead skipper",))


def test_competing_modifiers_require_a_corresponding_noun(evidence):
    syntax, line = evidence
    left = line(
        "Yas:PROPN:nsubj:1 used:VERB:ROOT:1 vans:NOUN:dobj:1:van with:ADP:prep:1 "
        "amber:ADJ:amod:5 signs:NOUN:pobj:3 and:CCONJ:cc:1 Ali:PROPN:nsubj:8 used:VERB:conj:1 "
        "vans:NOUN:dobj:8:van with:ADP:prep:8 green:ADJ:amod:12 signs:NOUN:pobj:10"
    )
    right = line(
        "Amber:ADJ:amod:1 van:NOUN:nsubj:2 carried:VERB:ROOT:2 8:NUM:nummod:4 kits:NOUN:dobj:2 "
        "and:CCONJ:cc:2 green:ADJ:amod:7 van:NOUN:nsubj:8 carried:VERB:conj:2 9:NUM:nummod:10 kits:NOUN:dobj:8"
    )
    assert grounded("Yas", "8 kits", (left, right), syntax, rivals=("Ali",)) == (0, 1)
    assert not grounded("Ali", "8 kits", (left, right), syntax, rivals=("Yas",))
    other = line(
        "Amber:ADJ:amod:1 boat:NOUN:nsubj:2 carried:VERB:ROOT:2 8:NUM:nummod:4 kits:NOUN:dobj:2 "
        "and:CCONJ:cc:2 green:ADJ:amod:7 boat:NOUN:nsubj:8 carried:VERB:conj:2 9:NUM:nummod:10 kits:NOUN:dobj:8"
    )
    assert not grounded("Yas", "8 kits", (left, other), syntax, rivals=("Ali",))


@pytest.mark.parametrize(
    "first,second,owner,anchor",
    [("van", "boat", "Ali", "9 kits"), ("boat", "van", "Yas", "8 kits")],
)
def test_one_compatible_head_cannot_license_its_unrelated_partner(
    evidence, first, second, owner, anchor
):
    syntax, line = evidence
    left = line(
        "Yas:PROPN:nsubj:1 used:VERB:ROOT:1 vans:NOUN:dobj:1:van with:ADP:prep:1 "
        "amber:ADJ:amod:5 signs:NOUN:pobj:3 and:CCONJ:cc:1 Ali:PROPN:nsubj:8 used:VERB:conj:1 "
        "vans:NOUN:dobj:8:van with:ADP:prep:8 green:ADJ:amod:12 signs:NOUN:pobj:10"
    )
    right = line(
        f"Amber:ADJ:amod:1 {first}:NOUN:nsubj:2 carried:VERB:ROOT:2 8:NUM:nummod:4 kits:NOUN:dobj:2 "
        f"and:CCONJ:cc:2 green:ADJ:amod:7 {second}:NOUN:nsubj:8 carried:VERB:conj:2 "
        "9:NUM:nummod:10 kits:NOUN:dobj:8"
    )
    assert not grounded(owner, anchor, (left, right), syntax)


@pytest.mark.parametrize("pos", ["NOUN", "ADJ"])
def test_nominalized_contrast_must_be_a_definite_independent_subject(evidence, pos):
    syntax, line = evidence
    left = line(
        "Fay:PROPN:nsubj:1 chose:VERB:ROOT:1 a:DET:det:4 large:ADJ:amod:4 tote:NOUN:dobj:1 "
        "while:SCONJ:mark:7 Kim:PROPN:nsubj:7 chose:VERB:advcl:1 a:DET:det:10 small:ADJ:amod:10 tote:NOUN:dobj:7"
    )
    right = line(
        f"The:DET:det:1 small:{pos}:nsubj:2 held:VERB:ROOT:2 8:NUM:nummod:4 jars:NOUN:dobj:2"
    )
    assert grounded("Kim", "8 jars", (left, right), syntax, rivals=("Fay",)) == (0, 1)
    assert not grounded("Fay", "8 jars", (left, right), syntax, rivals=("Kim",))
    unrelated = line(
        "The:DET:det:2 small:ADJ:amod:2 box:NOUN:nsubj:3 held:VERB:ROOT:3 8:NUM:nummod:5 jars:NOUN:dobj:3"
    )
    assert not grounded("Kim", "8 jars", (left, unrelated), syntax, rivals=("Fay",))
