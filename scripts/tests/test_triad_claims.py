"""No private examples, generated responses, models or scoring points."""

from dataclasses import FrozenInstanceError, asdict
import json
from pathlib import Path

import pytest


@pytest.fixture
def module(monkeypatch):
    root = Path(__file__).resolve().parents[2]
    for path in (
        "scripts",
        "services/grader/src",
        "packages/processor-policy/src",
        "services/generator/src",
        "apps/api/src",
    ):
        monkeypatch.syspath_prepend(str(root / path))
    import triad_claims

    return triad_claims


def document(module, spec):
    words, tokens = [], []
    start = sentence = 0
    for part in spec.split():
        if part == "|":
            sentence += 1
            continue
        word, pos, dep, head = part.split(":")
        tokens.append(
            dict(
                start=start,
                end=start + len(word),
                sent=sentence,
                head=int(head),
                dep=dep,
                pos=pos,
                lemma=word.casefold(),
                extra=[],
            )
        )
        words.append(word)
        start += len(word) + 1
    return module.Document(" ".join(words), tokens, {})


BASE = "Rui:PROPN:nsubj:1 mailed:VERB:ROOT:1 4:NUM:nummod:3 cards:NOUN:dobj:1"
PAIR = (
    BASE + " and:CCONJ:cc:1 Kim:PROPN:nsubj:6 mailed:VERB:conj:1 "
    "8:NUM:nummod:8 cards:NOUN:dobj:6"
)


def test_joint_claims_preserve_repeated_predicate_and_offsets(module):
    doc = document(module, PAIR)
    first, second = module.claims(doc)
    assert first.predicate != second.predicate
    assert [doc.literal(c.owner) for c in (first, second)] == ["Rui", "Kim"]
    assert [doc.literal(c.argument) for c in (first, second)] == ["4 cards", "8 cards"]
    assert [doc.literal(c.anchor) for c in (first, second)] == ["4", "8"]
    assert first.referent == second.referent == ("card",)
    assert first.sentence == second.sentence == (0, len(doc.text))
    assert json.loads(json.dumps(asdict(first)))["owner"] == [0, 3]
    with pytest.raises(FrozenInstanceError):
        first.owner = second.owner


@pytest.mark.parametrize(
    "spec",
    [
        BASE + " to:ADP:prep:1 Kim:PROPN:pobj:4",
        "4:NUM:nummod:1 cards:NOUN:nsubjpass:3 were:AUX:auxpass:3 mailed:VERB:ROOT:3 "
        "to:ADP:prep:3 Kim:PROPN:pobj:4 by:ADP:agent:3 Rui:PROPN:pobj:6",
    ],
)
def test_active_and_passive_swaps_follow_only_syntactic_actor(module, spec):
    for sender, recipient in [("Rui", "Kim"), ("Kim", "Rui")]:
        doc = document(
            module,
            spec.replace("Rui", "who").replace("Kim", recipient).replace("who", sender),
        )
        (claim,) = module.claims(doc)
        assert doc.literal(claim.owner) == sender
        assert doc.literal(claim.recipient) == recipient


@pytest.mark.parametrize(
    "spec",
    [
        PAIR.replace("and:", "or:"),
        PAIR.replace("Kim:PROPN", "She:PRON"),
        PAIR + " not:PART:neg:6",
        BASE + " ?:PUNCT:punct:1",
        BASE + " from:ADP:prep:1 Kim:PROPN:pobj:4",
        BASE + " possibly:ADV:advmod:1",
        BASE + " if:SCONJ:mark:1",
        BASE + " each:DET:det:3",
        BASE.replace("4:", "−4:"),
        BASE.replace("4:", "4-8:"),
        BASE.replace("4:", "3/0:"),
    ],
)
def test_never_trim_uncertainty_other_roles_or_an_unsafe_number(module, spec):
    assert module.claims(document(module, spec)) == []


def test_spans_and_ownership_never_cross_a_sentence(module):
    spec = "Kim:PROPN:nsubj:1 left:VERB:ROOT:1 | Rui:PROPN:nsubj:3 mailed:VERB:ROOT:3 4:NUM:nummod:5 cards:NOUN:dobj:3"
    doc = document(module, spec)
    (claim,) = module.claims(doc)
    assert doc.literal(claim.sentence) == "Rui mailed 4 cards"
    with pytest.raises(ValueError, match="Cross-sentence"):
        module.claims(
            document(module, spec.replace("Rui:PROPN:nsubj:3", "Rui:PROPN:nsubj:1"))
        )


def test_referent_and_units_survive_normalization(module):
    spec = "Rui:PROPN:nsubj:1 shipped:VERB:ROOT:1 500:NUM:nummod:3 grams:NOUN:dobj:1 of:ADP:prep:3 red:ADJ:amod:6 beans:NOUN:pobj:4"
    doc = document(module, spec)
    (claim,) = module.claims(doc)
    assert doc.literal(claim.argument) == "500 grams of red beans"
    assert (claim.kind, claim.magnitude, claim.unit) == ("measure", "1/2", "kilogram")
    assert claim.referent == ("red", "bean")


@pytest.mark.parametrize(
    "num,item,base,value,unit,referent,base_unit,base_referent",
    [
        ("5", "liters", "minute", "1/12000", "meter^3", (), "second", ()),
        ("300", "liters", "hour", "1/12000", "meter^3", (), "second", ()),
        ("4", "cards", "hour", "1/900", "", ("card",), "second", ()),
        ("4", "cards", "child", "4", "", ("card",), "", ("child",)),
    ],
)
def test_rates_keep_both_dimensions_and_referents(
    module, num, item, base, value, unit, referent, base_unit, base_referent
):
    spec = BASE.replace("4:", num + ":").replace("cards:", item + ":")
    spec += f" per:ADP:prep:3 {base}:NOUN:pobj:4"
    d = document(module, spec)
    (c,) = module.claims(d)
    assert (c.kind, c.magnitude, c.unit, c.referent) == ("rate", value, unit, referent)
    assert (c.denominator_unit, c.denominator_referent) == (base_unit, base_referent)
    assert d.literal(c.denominator) == base
    assert d.literal(c.argument) == f"{num} {item} per {base}"
    assert not module.claims(document(module, spec + " twice:ADV:advmod:1"))


@pytest.mark.parametrize(
    "extra",
    [
        "per:ADP:prep:3",
        "per:ADP:prep:3 month:NOUN:pobj:4",
        "per:ADP:prep:3 2:NUM:nummod:6 hours:NOUN:pobj:4",
        "per:ADP:prep:3 hour:NOUN:pobj:4 per:ADP:prep:3 person:NOUN:pobj:6",
    ],
)
def test_incomplete_or_ambiguous_rate_is_never_a_count(module, extra):
    assert not module.claims(document(module, BASE + " " + extra))


CHAIN = "Kim:PROPN:nsubj:1 operates:VERB:ROOT:1 Raven:PROPN:dobj:1 | "
RATE = (
    "The:DET:det:4 pump:NOUN:nsubj:7 at:ADP:prep:4 Raven:PROPN:pobj:5 "
    "moves:VERB:ROOT:7 5:NUM:nummod:9 liters:NOUN:dobj:7 per:ADP:prep:9 minute:NOUN:pobj:10"
)


def source_path(doc):
    from path_facts import facts
    from path_frames import dependency

    rows = facts("Compare Kim and Rui", doc, ("Kim", "Rui"), list(dependency(doc)), [])
    assert rows[0]["path"]
    return rows[0]["path"]


def test_only_verified_source_path_can_cite_qualified_rate_subject(module):
    doc = document(module, CHAIN + RATE)
    path = source_path(doc)
    assert not module.claims(doc)
    c = module.terminal(doc, path)
    assert doc.literal(c.subject) == "The pump at Raven"
    assert doc.literal(c.argument) == "5 liters per minute"
    assert (c.kind, c.magnitude, c.unit, c.denominator_unit) == (
        "rate",
        "1/12000",
        "meter^3",
        "second",
    )
    assert not module.claims(doc)
    for key, field, span in [
        ("steps", "source", doc.span([6])),
        ("steps", "predicate", doc.span([1])),
        ("steps", "target", doc.span([8, 9])),
        ("observation", "anchor", doc.span([9])),
    ]:
        copied = json.loads(json.dumps(path))
        row = copied["steps"][-1] if key == "steps" else copied[key]
        row[field] = list(span)
        assert module.terminal(doc, copied) is None
    for changed in [
        RATE.replace("5:NUM", "9:NUM"),
        RATE + " never:ADV:neg:7",
        RATE + " sometimes:ADV:advmod:7",
        RATE + " each:DET:det:11",
    ]:
        assert module.terminal(document(module, CHAIN + changed), path) is None


def test_terminal_delta_is_independently_rebound(module):
    spec = CHAIN + (
        "Raven:PROPN:nsubj:4 is:AUX:ROOT:4 3:NUM:nummod:6 meters:NOUN:npadvmod:7 "
        "above:ADP:prep:4 Cliff:PROPN:pobj:7"
    )
    doc = document(module, spec)
    doc.tokens[4]["lemma"] = "be"
    path = source_path(doc)
    c = module.terminal(doc, path)
    assert (doc.literal(c.baseline), c.direction) == ("Cliff", 1)
    path["observation"]["difference"]["direction"] = -1
    assert module.terminal(doc, path) is None


@pytest.mark.parametrize("joint", [False, True])
def test_repeated_amounts_in_distinct_clauses_retain_global_offsets(module, joint):
    peer = "conj:1" if joint else "ROOT:8"
    spec = (
        "Raven:PROPN:nsubj:1 is:AUX:ROOT:1 3:NUM:nummod:3 meters:NOUN:npadvmod:4 "
        "above:ADP:prep:1 Cliff:PROPN:pobj:4 "
        + ("and:CCONJ:cc:1 " if joint else ".:PUNCT:punct:1 | ")
        + f"Finch:PROPN:nsubj:8 is:AUX:{peer} 3:NUM:nummod:10 meters:NOUN:npadvmod:11 "
        "below:ADP:prep:8 Hill:PROPN:pobj:11"
    )
    doc = document(module, spec)
    doc.tokens[1]["lemma"] = doc.tokens[8]["lemma"] = "be"
    first, second = module.claims(doc)
    assert (first.anchor, second.anchor) == (doc.span([2]), doc.span([9]))
    assert (first.direction, second.direction) == (1, -1)
    assert doc.literal(second.baseline) == "Hill"


def test_public_verbnet_measurement_and_polarity(module):
    import diagnose_relations as p

    name = "reading_relation_answer_syntax_v1.json"
    roles = p._public("reading_relation_lexicon_v1.json")["roles"]
    examples = p._public("reading_relation_answers_v1.json")
    texts = sorted({e[k] for e in examples for k in ("question", "answer")})
    syntax = p.load(p.FIXTURES / name, texts, p.PUBLIC[name])

    def doc(t):
        return module.Document(t, syntax[t], roles)

    for text in texts:
        assert bool(module.claims(doc(text))) == ("not" not in text and "?" not in text)
    d = doc("A load for Nadia weighed 360000 grams.")
    (c,) = module.claims(d)
    assert [
        d.literal(x) for x in (c.owner, c.subject, c.owner_marker, c.predicate)
    ] == ["Nadia", "load", "for", "weighed"]
    assert c.magnitude == "360" and c.unit == "kilogram"
    assert not module.claims(module.Document(d.text, d.tokens, {}))


def test_public_deltas_require_both_roles_and_preserve_direction(module):
    import diagnose_operands as p

    cases = json.loads(
        p.checked(p.FIXTURES / "operand_controls_v1.json", p.CONTROLS, text=True)
    )
    texts = sorted({e[k] for e in cases for k in ("source", "answer")})
    syntax = p.load(p.FIXTURES / "operand_syntax_v1.json", texts, p.SYNTAX)
    for text in texts:
        doc = module.Document(text, syntax[text], {})
        result = module.claims(doc)
        if text in {
            "Maya is not 12 centimeters taller than Leon.",
            "Ashford is 3 meters above Belmont but below Clifton.",
            "Maya is 12 kilograms heavier than Leon.",
            "Windermere is 200 meters narrower.",
        }:
            assert result == []
            continue
        (c,) = result
        assert c.kind == "delta" and c.axes and doc.literal(c.owner) == text.split()[0]
        assert doc.literal(c.baseline) == text.split()[-1].rstrip(".")
        assert c.direction == (
            -1 if doc.literal(c.operator) in {"below", "shorter", "narrower"} else 1
        )
