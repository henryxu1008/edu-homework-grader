"""Isolated checks for literal evidence, role alignment and joint diagnostics."""

from pathlib import Path

import pytest


@pytest.fixture
def tool(monkeypatch):
    root = Path(__file__).resolve().parents[2]
    for folder in (
        "scripts",
        "apps/api/src",
        "services/generator/src",
        "services/grader/src",
        "packages/processor-policy/src",
    ):
        monkeypatch.syspath_prepend(str(root / folder))
    import event_evidence

    return event_evidence


def test_literal_anchor_escapes_patterns_preserves_unicode_and_refuses_repeats(tool):
    text = "A0B took a cab. Åsa saw A.B near (gate+2)."
    for literal in ("A.B", "Åsa", "(gate+2)"):
        start = text.index(literal)
        assert tool.locate(text, literal) == (start, start + len(literal))
    for fragment in ("", " Åsa", "Åsa ", "sa", "ÅSA", "A.*B", "gat"):
        assert tool.locate(text, fragment) is None
    assert tool.locate("A.B met A.B", "A.B") is None
    assert tool.locate("13 31", "3") is None


@pytest.mark.parametrize(
    "whole,fragment",
    [
        ("10.75", "10"),
        ("10.75", "75"),
        (".75", "75"),
        ("-6", "6"),
        ("+6", "6"),
        ("− 6", "6"),
        ("5/9", "5"),
        ("5/9", "9"),
        ("8:3", "3"),
        ("8:3", "8"),
        ("1,600", "600"),
        ("1,600", "1"),
        ("27%", "27"),
        ("3 / 8", "3"),
        ("3 / 8", "8"),
        ("3 %", "3"),
    ],
)
def test_number_fragments_cannot_be_bound(tool, whole, fragment):
    text = f"Zed stored {whole} liters."
    assert tool.bind(text, ("Zed", "stored", fragment, "liters", "")) is None
    event = tool.bind(text, ("Zed", "stored", whole, "liters", ""))
    assert event is not None
    assert text[slice(*event.spans[2])] == whole


def test_sentence_initial_cardinal_is_not_a_decimal_tail(tool):
    assert tool.bind(
        "Jo arrived. 3 parcels followed.", ("", "followed", "3", "parcels", "")
    )


def test_unbound_missing_overlapping_and_truncated_evidence(tool):
    text = "Jo gave Rae 7 red pins."
    roles = ("Jo", "gave", "7", "red pins", "Rae")
    event = tool.bind(text, roles)
    assert event.inside(tool.locate(text, text))
    assert not event.inside(tool.locate(text, "gave Rae 7 red pins"))
    assert not event.inside(None)
    for idx, replacement in (
        (0, "Joe"),
        (2, ""),
        (2, "7 red"),
        (4, "pins"),
        (1, "gave Rae"),
    ):
        assert tool.bind(text, roles[:idx] + (replacement,) + roles[idx + 1 :]) is None


@pytest.mark.parametrize(
    "links",
    [
        [("She", "Rae"), ("She", "Mia")],
        [("Mia", "She")],
        [("She", "absent")],
        [("She", "She")],
        [("She", "Mia"), ("Mia", "She")],
    ],
)
def test_ambiguous_invalid_or_forward_links_are_not_accepted(tool, links):
    assert not tool.unique_links("Mia met Rae. She waited.", links)


def _parse(spec):
    tokens, words = [], []
    offset = 0
    for part in spec.split():
        word, pos, dep, head, *lemma = part.split("/")
        tokens.append(
            dict(
                start=offset,
                end=offset + len(word),
                pos=pos,
                dep=dep,
                head=int(head),
                sent=0,
                extra=[],
                lemma=lemma[0] if lemma else word.lower(),
            )
        )
        words.append(word)
        offset += len(word) + 1
    return " ".join(words), tokens


def test_consensus_requires_a_pronoun_and_the_same_noun_head(tool):
    text, tokens = _parse(
        "The/DET/det/1 crane/NOUN/nsubj/2 moved/VERB/ROOT/2 It/PRON/nsubj/4 stopped/VERB/conj/2"
    )
    first = {("It", "The crane")}
    second = {("It", "crane")}
    assert tool.consensus(text, tokens, first, second) == second
    assert not tool.consensus(text, tokens, set(), second)
    assert not tool.consensus(text, tokens, {("It", "crane moved")}, second)
    tokens[3]["pos"] = "PROPN"
    assert not tool.consensus(text, tokens, first, second)


@pytest.mark.parametrize("pos", ["NOUN", "PROPN"])
def test_competing_ordinary_or_named_entities_veto_even_agreement(tool, pos):
    text, tokens = _parse(
        f"Pilot/{pos}/nsubj/1 greeted/VERB/ROOT/1 skipper/{pos}/dobj/1 He/PRON/nsubj/4 left/VERB/conj/1"
    )
    links = {("He", "Pilot")}
    assert not tool.consensus(text, tokens, links, links)


TEXT = "Eve arrived. She moved 2 boxes."
EVENT = ["She", "moved", "2", "boxes", ""]
LINK = ["She", "Eve"]


def _measure(tool, events, links, *, status="ok", resolver=None):
    pytest.importorskip("scipy.optimize")
    case = dict(text=TEXT, kind="pronoun", events=[EVENT], links=[LINK])
    row = dict(text=TEXT, events=events, links=links, status=status)
    return tool.measure([case], {TEXT: row}, resolver=resolver)


def test_forwarded_owner_cannot_replace_a_literal_event_and_link(tool):
    raw = _measure(tool, [["Eve", *EVENT[1:]]], [])
    assert raw["hit_links"] == raw["hit_events"] == raw["correct_after_resolution"] == 0
    missing = _measure(tool, [EVENT], [])
    assert missing["exact"] == 1
    assert missing["correct_after_resolution"] == missing["exact_with_links"] == 0
    resolved = _measure(tool, [EVENT], [], resolver={TEXT: {tuple(LINK)}})
    assert resolved["correct_after_resolution"] == resolved["exact_with_links"] == 1


def test_bad_predictions_count_against_both_denominators(tool):
    stats = _measure(
        tool, [EVENT, ["She", "moved", "19", "boxes", ""]], [LINK, ["Someone", "Eve"]]
    )
    assert stats["predicted_events"] == stats["predicted_links"] == 2
    assert stats["hit_events"] == stats["hit_links"] == 1
    assert stats["unbound"] == stats["unbound_links"] == 1
    assert stats["correct_after_resolution"] == 1
    assert stats["exact"] == stats["exact_with_links"] == 0
    only_bad_link = _measure(tool, [EVENT], [LINK, ["Someone", "Eve"]])
    assert only_bad_link["exact"] == 1
    assert only_bad_link["exact_with_links"] == 0
    duplicate = _measure(tool, [EVENT, EVENT], [LINK, LINK])
    assert duplicate["hit_events"] == duplicate["hit_links"] == 1
    assert duplicate["predicted_events"] == duplicate["predicted_links"] == 2
    assert duplicate["exact_with_links"] == 0


def test_failures_stay_in_denominator_and_never_carry_predictions(tool):
    stats = _measure(tool, [], [], status="timeout")
    assert stats["texts"] == stats["true_events"] == stats["true_links"] == 1
    assert stats["hit_events"] == stats["hit_links"] == stats["exact"] == 0
    for events, links in (([EVENT], []), ([], [LINK])):
        with pytest.raises(ValueError, match="status"):
            _measure(tool, events, links, status="timeout")
    for events, links in (([EVENT[:-1]], []), ([], [["She", None]])):
        with pytest.raises(ValueError, match="shape"):
            _measure(tool, events, links)


def test_swapped_values_do_not_select_event_partners(tool):
    pytest.importorskip("scipy.optimize")
    text = "Jo packed 3 lamps and Lin sold 9 coats."
    case = dict(
        text=text,
        kind="swapped",
        links=[],
        events=[["Jo", "packed", "3", "lamps", ""], ["Lin", "sold", "9", "coats", ""]],
    )
    row = dict(
        text=text,
        links=[],
        events=[["Lin", "sold", "3", "coats", ""], ["Jo", "packed", "9", "lamps", ""]],
    )
    stats = tool.measure([case], {text: row})
    assert stats["roles"]["actor_hit"] == stats["roles"]["action_hit"] == 2
    assert stats["roles"]["amount_hit"] == stats["hit_events"] == 0


def test_identity_checks_the_actor_of_the_actual_verb(tool):
    from event_alignment import _identity

    text, tokens = _parse(
        "Rui/PROPN/nsubj/1 sent/VERB/ROOT/1/send Kim/PROPN/dative/1 four/NUM/nummod/4 letters/NOUN/dobj/1"
    )

    def match(sender, recipient):
        event = tool.bind(text, (sender, "sent", "four", "letters", recipient))
        assert event is not None
        return _identity(
            text, tokens, event, {sender.lower()}, set(), ("subject", "send"), {}
        )

    assert match("Rui", "Kim") == 1
    assert match("Kim", "Rui") is None
