"""Offline controls with synthetic dependency trees and adversarial edits."""

from pathlib import Path
import pytest


@pytest.fixture
def study(monkeypatch):
    root = Path(__file__).resolve().parents[2]
    for p in (
        "scripts",
        "scripts/tests",
        "services/grader/src",
        "packages/processor-policy/src",
    ):
        monkeypatch.syspath_prepend(str(root / p))
    import response_roles as r
    import test_triad_claims as f
    import response_compare as c

    def parse(spec):
        doc = f.document(r, spec)
        for t in doc.tokens:
            if t["dep"] == "conj":
                t["extra"] = [["conj:and", t["head"]]]
        return doc

    return r, parse, c


PAIR = "Compare:VERB:ROOT:0 Ali:PROPN:dobj:0 and:CCONJ:cc:1 Zee:PROPN:conj:1"
ONE = "Ali:PROPN:nsubj:1 sent:VERB:ROOT:1 8:NUM:nummod:3 coins:NOUN:dobj:1"
TWO = (
    ONE
    + " and:CCONJ:cc:1 Zee:PROPN:nsubj:6 sent:VERB:conj:1 6:NUM:nummod:8 coins:NOUN:dobj:6"
)
GAP = ONE + " and:CCONJ:cc:1 Zee:PROPN:nsubj:6 6:NUM:conj:1"


@pytest.mark.parametrize("spec", [GAP, TWO])
@pytest.mark.parametrize(
    ("change", "expected"),
    [
        ({}, ["8", "6"]),
        ({"Ali": "Zee", "Zee": "Ali"}, ["6", "8"]),
        ({"8:NUM": "6:NUM", "6:NUM": "8:NUM"}, ["6", "8"]),
        ({"6:NUM": "8:NUM"}, ["8", "8"]),
    ],
)
def test_joint_permutations(study, spec, change, expected):
    r, doc, _ = study
    for i, (k, v) in enumerate(change.items()):
        spec = spec.replace(k, f"@{i}@")
    for i, v in enumerate(change.values()):
        spec = spec.replace(f"@{i}@", v)
    answer = doc(spec)
    trace = r.project(doc(PAIR), answer)
    assert trace["action"] == "teacher_review"
    assert [answer.literal(link["number"]) for link in trace["links"]] == expected
    for link in trace["links"]:
        assert link["owner"] == link["route"][0]["span"]
        assert link["number"] == link["route"][-1]["span"]


def test_ellipsis_preserves_shared_predicate_not_missing_quantity(study):
    r, doc, _ = study
    d = doc(GAP)
    left, right = r.project(doc(PAIR), d)["links"]
    assert left["predicate"] == right["predicate"] == right["shared_from"]
    assert not left["shared_from"]
    d.tokens[-1]["extra"] = []
    assert not any(r.project(doc(PAIR), d)["links"])


@pytest.mark.parametrize(
    "spec",
    [
        ONE + " not:PART:neg:1",
        ONE + " ?:PUNCT:punct:1",
        ONE + " perhaps:ADV:advmod:1 could:AUX:aux:1",
        ONE + " to:ADP:prep:1 Zee:PROPN:pobj:4",
        ONE + " and:CCONJ:cc:0 Zee:PROPN:conj:0",
        ONE + " 7:NUM:nummod:3",
        ONE + " and:CCONJ:cc:1 4:NUM:conj:1",
        ONE + " | Ali:PROPN:nsubj:5 sent:VERB:ROOT:5 9:NUM:dobj:5",
        GAP.replace("Zee", "Ali"),
        GAP.replace("Zee", "they").replace("they:PROPN", "they:PRON"),
        "Zee:PROPN:nsubj:1 helped:VERB:ROOT:1 Ali:PROPN:dobj:1",
    ],
)
def test_insufficient_and_ambiguous(study, spec):
    r, doc, _ = study
    assert not any(r.project(doc(PAIR), doc(spec))["links"])


def test_role_is_not_limited_to_subject(study):
    r, doc, _ = study
    d = doc(
        "Box:NOUN:nsubj:1 held:VERB:ROOT:1 5:NUM:nummod:3 coins:NOUN:dobj:1 for:ADP:prep:3 Ali:PROPN:pobj:4"
    )
    x, y = r.project(doc(PAIR), d)["links"]
    assert not y and d.literal(x["owner"]) == "Ali"
    assert x["route"][0]["dep"] == "pobj"


def test_compound_number_and_denominator_ambiguity(study):
    r, doc, _ = study
    d = doc(
        "Zee:PROPN:nsubj:1 sent:VERB:ROOT:1 two:NUM:compound:3 hundred:NUM:nummod:6 and:CCONJ:cc:3 five:NUM:conj:3 cards:NOUN:dobj:1"
    )
    assert (
        d.literal(r.project(doc(PAIR), d)["links"][1]["number"])
        == "two hundred and five"
    )
    other = doc(ONE + " per:ADP:prep:3 3:NUM:nummod:6 trips:NOUN:pobj:4")
    assert not any(r.project(doc(PAIR), other)["links"])


DELTA = "Ali:PROPN:nsubj:1 is:AUX:ROOT:1 3:NUM:nummod:3 meters:NOUN:npadvmod:4 above:ADP:prep:1 Port:PROPN:pobj:4"


@pytest.mark.parametrize(
    ("before", "after", "expected"),
    [
        ("Port", "Port", "equal"),
        ("Port", "Pier", "insufficient"),
        ("above", "below", "different"),
        ("3:NUM", "4:NUM", "different"),
        ("above:ADP:prep:1 Port:PROPN:pobj:4", "away:ADV:advmod:1", "insufficient"),
        ("Port:PROPN", "it:PRON", "insufficient"),
    ],
)
def test_ablation_of_baseline_and_sign(study, before, after, expected):
    r, doc, c = study
    q = doc(PAIR + " with:ADP:prep:0 Port:PROPN:pobj:4")
    s = doc(DELTA)
    a = doc(DELTA.replace(before, after))
    trace = r.project(q, a)
    target = dict(
        focus=trace["focus"][0],
        path=dict(
            path=dict(
                steps=[dict(predicate=s.span([1]), target=s.span([2, 5]))],
                observation=dict(anchor=s.span([2])),
            )
        ),
    )
    record = dict(
        question_sha256=r.digest(q.text),
        source_sha256=r.digest(s.text),
        targets=[target, dict(focus=trace["focus"][1])],
    )
    t = c.compare(q, s, a, record, trace)
    assert t["positions"][0]["comparison"] == expected
    assert t["action"] == "teacher_review"
    with pytest.raises(ValueError):
        c.compare(q, s, a, record, dict(trace, answer_sha256="old"))


def test_cross_role_list_cannot_share_event(study):
    r, doc, _ = study
    a = doc(
        ONE
        + " and:CCONJ:cc:3 3:NUM:nummod:6 pictures:NOUN:conj:3 of:ADP:prep:6 Zee:PROPN:pobj:7"
    )
    t = r.project(doc(PAIR), a)
    assert all(t["locations"])
    assert t["links"][0] and not t["links"][1]


@pytest.mark.parametrize(
    "alter", ["less", "almost", "noun_prefix", "noun_suffix", "source_bound"]
)
def test_whole_nominals_and_bounds_required(study, alter):
    r, doc, c = study
    base = {
        "noun_prefix": "East:PROPN:compound:6 Port:PROPN:pobj:4",
        "noun_suffix": "Port:PROPN:compound:6 Station:PROPN:pobj:4",
    }.get(alter, "Port:PROPN:pobj:4")
    q = doc(PAIR + " with:ADP:prep:0 " + base)
    approx = "Ali:PROPN:nsubj:1 is:AUX:ROOT:1 almost:ADV:advmod:3 3:NUM:nummod:4 meters:NOUN:npadvmod:5 above:ADP:prep:1 Port:PROPN:pobj:5"
    less = "Ali:PROPN:nsubj:1 is:AUX:ROOT:1 less:ADJ:amod:4 than:ADP:quantmod:2 4:NUM:nummod:5 meters:NOUN:npadvmod:6 above:ADP:prep:1 Port:PROPN:pobj:6"
    s = doc(approx if alter == "source_bound" else DELTA)
    a = doc({"less": less, "almost": approx}.get(alter, DELTA))
    trace = r.project(q, a)
    i = len(s.tokens) - 4
    target = dict(
        focus=trace["focus"][0],
        path=dict(
            path=dict(
                steps=[dict(predicate=s.span([1]), target=s.span([i, i + 3]))],
                observation=dict(anchor=s.span([i])),
            )
        ),
    )
    record = dict(
        question_sha256=r.digest(q.text),
        source_sha256=r.digest(s.text),
        targets=[target, dict(focus=trace["focus"][1])],
    )
    item = c.compare(q, s, a, record, trace)["positions"][0]
    assert item["fragment"] in {"equal", "different"}
    assert item["comparison"] == "insufficient" and item["missing"]
