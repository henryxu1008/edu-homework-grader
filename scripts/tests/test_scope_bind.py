"""Hand-authored dependency trees. Never consult historical answer keys."""

from pathlib import Path
import pytest


@pytest.fixture
def study(monkeypatch):
    root = Path(__file__).resolve().parents[2]
    for p in (
        "scripts",
        "scripts/tests",
        "apps/api/src",
        "services/grader/src",
        "services/generator/src",
        "packages/processor-policy/src",
    ):
        monkeypatch.syspath_prepend(str(root / p))
    import scope_query as q
    import scope_bind as b
    from test_triad_claims import document

    def doc(spec):
        d = document(q, spec)
        for t in d.tokens:
            if t["dep"] == "conj":
                t["extra"] = [["conj:and", t["head"]]]
            t["lemma"] = {
                "did": "do",
                "sold": "sell",
                "coins": "coin",
                "pens": "pen",
                "bought": "buy",
            }.get(t["lemma"], t["lemma"])
        return d

    return b, doc


ONE = "How:SCONJ:advmod:1 many:ADJ:amod:2 coins:NOUN:dobj:5 did:AUX:aux:5 Jo:PROPN:nsubj:5 sell:VERB:ROOT:5"
PAIR = (
    ONE
    + " and:CCONJ:cc:5 how:SCONJ:advmod:8 many:ADJ:amod:9 coins:NOUN:dobj:12 did:AUX:aux:12 Lin:PROPN:nsubj:12 sell:VERB:conj:5 ?:PUNCT:punct:5"
)
EACH = "How:SCONJ:advmod:1 many:ADJ:amod:2 coins:NOUN:dobj:8 did:AUX:aux:8 Jo:PROPN:nsubj:8 and:CCONJ:cc:4 Lin:PROPN:conj:4 each:DET:dep:8 sell:VERB:ROOT:8 ?:PUNCT:punct:8"
SOURCE = "Jo:PROPN:nsubj:1 sold:VERB:ROOT:1 7:NUM:nummod:3 coins:NOUN:dobj:1 .:PUNCT:punct:1 | Lin:PROPN:nsubj:6 sold:VERB:ROOT:6 4:NUM:nummod:8 coins:NOUN:dobj:6 .:PUNCT:punct:6"


@pytest.mark.parametrize("question", [PAIR, EACH])
@pytest.mark.parametrize(
    "change,expected",
    [
        ("same", "equivalent"),
        ("reordered", "equivalent"),
        ("swapped", "conflict"),
        ("absent", "insufficient"),
        ("wrong_event", "insufficient"),
        ("wrong_item", "insufficient"),
        ("duplicate", "insufficient"),
        ("negated", "insufficient"),
        ("other_owner", "insufficient"),
    ],
)
def test_many(study, question, change, expected):
    b, doc = study
    text = {
        "same": SOURCE,
        "reordered": SOURCE.replace("Jo", "Tmp")
        .replace("Lin", "Jo")
        .replace("Tmp", "Lin")
        .replace("7:NUM", "4:NUM")
        .replace("4:NUM:nummod:8", "7:NUM:nummod:8"),
        "swapped": SOURCE.replace("Jo", "Tmp")
        .replace("Lin", "Jo")
        .replace("Tmp", "Lin"),
        "absent": SOURCE.split("|")[0],
        "wrong_event": SOURCE.replace("sold", "bought", 1),
        "wrong_item": SOURCE.replace("coins", "pens", 1),
        "duplicate": SOURCE.replace("Lin", "Jo"),
        "negated": SOURCE.replace(".:PUNCT:punct:6", "not:PART:neg:6 .:PUNCT:punct:6"),
        "other_owner": SOURCE.replace("Lin", "Vic"),
    }[change]
    result = b.trace(doc(question), doc(SOURCE), doc(text))
    assert result["action"] == "teacher_review" and len(result["bindings"]) == 2
    assert result["state"] == expected, result["reason"]
    if change == "reordered":
        assert result["bindings"][0]["answer"]["index"] == 1


def test_joint_is_not_distributive(study):
    b, doc = study
    joint = EACH.replace("each:DET:dep:8 ", "").replace(":8", ":7")
    x = b.trace(doc(joint), doc(SOURCE), doc(SOURCE))
    assert x["query"]["kind"] == "contrast" and x["state"] == "insufficient"


def test_duplicate_bindings_are_ambiguous_even_at_same_amount(study):
    b, doc = study
    x = b.trace(doc(PAIR), doc(SOURCE.replace("Lin", "Jo")), doc(SOURCE))
    assert x["bindings"][0]["source"]["state"] == "ambiguous"
    assert x["state"] == "insufficient"


def test_two_questions_same_actor_different_items(study):
    b, doc = study
    q = PAIR.replace("Lin", "Jo").replace("coins:NOUN:dobj:12", "pens:NOUN:dobj:12")
    s = SOURCE.replace("Lin", "Jo").replace("coins:NOUN:dobj:6", "pens:NOUN:dobj:6")
    assert b.trace(doc(q), doc(s), doc(s))["state"] == "equivalent"


def test_reject_crossed_modifier(study):
    b, doc = study
    q = doc(PAIR.replace("?:PUNCT", "in:ADP:prep:5 Rome:PROPN:pobj:13 ?:PUNCT"))
    assert b.plan(q).kind == "crossed_attachment"


def test_assigned_subset_is_still_a_competitor(study):
    b, doc = study
    q = doc(
        PAIR.replace("Lin", "Jo").replace(
            "?:PUNCT", "to:ADP:prep:12 Al:PROPN:pobj:13 ?:PUNCT"
        )
    )
    d = doc(
        SOURCE.replace("Lin", "Jo").replace(
            ".:PUNCT:punct:6", "to:ADP:prep:6 Al:PROPN:pobj:9 .:PUNCT:punct:6"
        )
    )
    t = b.trace(q, d, d)
    assert t["state"] == "insufficient"
    assert t["bindings"][0]["local_reason"] == "source_ambiguous"


def test_no_leak_from_previous_scope(study):
    b, doc = study
    d = doc(PAIR)
    slots = b.plan(d).slots
    assert slots[0].governor not in slots[1].scope
    assert slots[1].governor not in slots[0].scope
    assert [d.literal(s.frame.pivot) for s in slots] == ["sell", "sell"]
    assert all(s.frame.value is None for s in slots)
    changed = doc(SOURCE.replace("7:NUM", "9:NUM"))
    before = b.trace(d, doc(SOURCE), doc(SOURCE))
    after = b.trace(d, changed, doc(SOURCE))
    assert before["state"] == "equivalent" and after["state"] == "conflict"
    assert before["source_sha256"] != after["source_sha256"]
    assert (
        b.trace(doc(PAIR.replace("Jo", "Una")), doc(SOURCE), doc(SOURCE))["state"]
        == "insufficient"
    )
    assert (
        b.trace(d, doc(SOURCE), doc(SOURCE.replace("Lin", "Jo")))["state"]
        == "insufficient"
    )
