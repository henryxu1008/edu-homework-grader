"""Versioned public fixtures only. No data from the historical cohort."""

from copy import deepcopy
from pathlib import Path
import pytest


@pytest.fixture
def offline(monkeypatch):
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
    import scope_audit as audit
    import test_scope_bind as examples
    from scope_compose import project
    from test_triad_claims import document
    import scope_query

    def doc(spec):
        d = document(scope_query, spec)
        for t in d.tokens:
            if t["dep"] == "conj":
                t["extra"] = [["conj:and", t["head"]]]
            t["lemma"] = {"sold": "sell", "did": "do", "coins": "coin"}.get(
                t["lemma"], t["lemma"]
            )
        return d

    return audit, examples, project, doc


def test_held_seal_and_development(offline):
    audit, *_ = offline
    report, records, questions = audit.synthetic()
    assert len(questions) == 16 and len(records) == 96
    assert report["first"]["outcomes"] == {
        "equivalent->equivalent": 2,
        "conflict->conflict": 3,
        "equivalent->insufficient": 30,
        "conflict->insufficient": 27,
        "insufficient->insufficient": 34,
    }
    assert report["changes"] == {
        "insufficient->conflict": 6,
        "insufficient->equivalent": 6,
    }
    for r in records:
        for run in ("first", "development"):
            p = r[run]
            assert p["action"] == "teacher_review"
            assert p["state"] in {"insufficient", r["expected"]}
            if p["state"] != "insufficient":
                assert p["query"]["licensed"]
                assert not p["source_gaps"] and not p["answer_gaps"]
                for side in ("source", "answer"):
                    pairs = [b[side] for b in p["bindings"]]
                    assert all(m["state"] == "matched" for m in pairs)
                    assert len({m["index"] for m in pairs}) == len(pairs)


@pytest.mark.parametrize(
    "case",
    [
        "swapped",
        "correct",
        "replacement",
        "missing",
        "duplicate",
        "partial_contradiction",
    ],
)
def test_independent_sentences(offline, case):
    _, x, project, doc = offline
    q = doc(
        x.ONE
        + " ?:PUNCT:punct:5 | How:SCONJ:advmod:8 many:ADJ:amod:9 coins:NOUN:dobj:12 did:AUX:aux:12 Lin:PROPN:nsubj:12 sell:VERB:ROOT:12 ?:PUNCT:punct:12"
    )
    s = doc(x.SOURCE)
    changes = {
        "correct": x.SOURCE,
        "swapped": x.SOURCE.replace("Jo", "Tmp")
        .replace("Lin", "Jo")
        .replace("Tmp", "Lin"),
        "replacement": x.SOURCE.replace("Lin", "Ken"),
        "missing": x.SOURCE.split("|")[0],
        "duplicate": x.SOURCE.replace("Lin", "Jo"),
        "partial_contradiction": x.SOURCE.split("|")[0].replace("7:NUM", "9:NUM"),
    }
    p = project(q, s, doc(changes[case]))
    assert p["state"] == {"correct": "equivalent", "swapped": "conflict"}.get(
        case, "insufficient"
    )
    a, b = p["query"]["slots"]
    assert max(a["scope"]) < min(b["scope"])
    assert q.literal(b["focus_span"]) == "Lin"


@pytest.mark.parametrize(
    "suffix", ["in:ADP:prep:5 Rome:PROPN:pobj:13", "on:ADP:prep:5 Monday:PROPN:pobj:13"]
)
def test_no_crossed_repair(offline, suffix):
    _, x, project, doc = offline
    q = doc(x.PAIR.replace("?:PUNCT", suffix + " ?:PUNCT"))
    assert project(q, doc(x.SOURCE), doc(x.SOURCE))["state"] == "insufficient"


def test_composition_does_not_certify_a_joint_subject(offline):
    _, x, project, doc = offline
    q = doc(x.EACH.replace("each:DET:dep:8 ", "").replace(":8", ":7"))
    assert not project(q, doc(x.SOURCE), doc(x.SOURCE))["query"]["licensed"]


def test_frame_alternatives_remain_non_decisional(offline):
    _, x, project, doc = offline
    q = doc(x.PAIR)
    s = doc(x.SOURCE)
    vocab = {"sell": [["a", "Agent", "Theme"], ["b", "Theme", "Value"], ["c", "Agent"]]}
    before = deepcopy(q.tokens)
    with_roles = project(q, s, s, vocab)
    assert with_roles["state"] == project(q, s, s)["state"] == "equivalent"
    assert {f["role"] for f in with_roles["evidence"][0]["frames"]} == {
        "Agent",
        "Theme",
    }
    assert q.tokens == before


def test_quantified_unit_is_cited_but_never_fills_an_unproven_frame(offline):
    _, _, project, doc = offline
    q = doc(
        "How:SCONJ:advmod:1 many:ADJ:amod:2 coins:NOUN:dobj:6 did:AUX:aux:6 each:DET:det:5 merchant:NOUN:nsubj:6 sell:VERB:ROOT:6 ?:PUNCT:punct:6"
    )
    s = doc("Jo:PROPN:nsubj:1 sold:VERB:ROOT:1 2:NUM:nummod:3 coins:NOUN:dobj:1")
    p = project(q, s, s)
    assert p["evidence"][0]["unit_candidate"]["head"] == 5
    assert p["query"]["slots"][0]["denominator"] is None
    assert p["state"] == "insufficient"


@pytest.mark.parametrize("change", ["bool", "shift", "duplicate", "missing"])
def test_label_validation(offline, change):
    audit, *_ = offline
    claim = dict(focus=0, predicate=1, denominator=None, baseline=None)
    item = dict(id=1, variables=[claim])
    if change == "bool":
        claim["predicate"] = True
    if change == "shift":
        claim["focus"] = 2
    records = [dict(id=1, tokens=["A", "B"])]
    with pytest.raises(ValueError):
        audit._labels(
            records,
            [] if change == "missing" else [item] * (2 if change == "duplicate" else 1),
        )


def test_history_has_to_join_on_the_same_point(offline):
    from diagnose_scopes import join_points

    with pytest.raises(ValueError, match="point"):
        join_points(
            [dict(points=1, residual=[])],
            [dict(index=0, routes=[])],
            [],
            [dict(index=0, decisions=[dict(slot=1)])],
        )


@pytest.mark.parametrize(
    "prep,a,b", [("in", "Rome", "Italy"), ("before", "Monday", "Friday")]
)
def test_names_do_not_certify_disjoint_sets(offline, prep, a, b):
    from scope_compose import _disjoint
    from kernel_graph import Frame, Argument

    def restrict(name):
        return Frame(
            "count", "sell", (0, 4), (Argument("oblique:" + prep, (name,), (6, 10)),)
        )

    assert not _disjoint(restrict(a), restrict(b))


def test_preserve_cross_clause_enhanced_edges(offline):
    _, _, _, doc = offline
    from scope_compose import statements

    d = doc(
        "Ali:PROPN:nsubj:1 sold:VERB:ROOT:1 3:NUM:nummod:3 coins:NOUN:dobj:1 and:CCONJ:cc:1 sold:VERB:conj:1 6:NUM:nummod:7 cards:NOUN:dobj:5 in:ADP:prep:5 Rome:PROPN:pobj:8 .:PUNCT:punct:1"
    )
    d.tokens[0]["extra"] = [["nsubj", 5]]
    assert len(statements(d)[0]) == 2
    d.tokens[8]["extra"] = [["prep", 1]]
    facts, gaps = statements(d)
    assert not facts and gaps


@pytest.mark.parametrize("shared", [False, True])
def test_object_projection_keeps_shared_restrictions(offline, shared):
    _, _, project, doc = offline
    from scope_compose import statements

    d = doc(
        "Jo:PROPN:nsubj:1 sold:VERB:ROOT:1 3:NUM:nummod:4 red:ADJ:amod:4 "
        "coins:NOUN:dobj:1 and:CCONJ:cc:4 4:NUM:nummod:7 cards:NOUN:conj:4 .:PUNCT:punct:1"
    )
    d.tokens[7]["extra"].append(["dobj", 1])
    if shared:
        d.tokens[3]["extra"] = [["amod", 7]]
    facts, gaps = statements(d)
    if not shared:
        assert len(facts) == 2 and not gaps
        return
    assert not facts and gaps
    q = doc(
        "How:SCONJ:advmod:1 many:ADJ:amod:2 cards:NOUN:dobj:5 did:AUX:aux:5 "
        "Jo:PROPN:nsubj:5 sell:VERB:ROOT:5 ?:PUNCT:punct:5"
    )
    a = doc("Jo:PROPN:nsubj:1 sold:VERB:ROOT:1 4:NUM:nummod:3 cards:NOUN:dobj:1")
    for s, answer in ((d, a), (a, d)):
        result = project(q, s, answer)
        assert result["state"] == "insufficient"
        assert result["action"] == "teacher_review"


@pytest.mark.parametrize(
    "spec,role,root,modifier",
    [
        (
            "How:SCONJ:advmod:1 many:ADJ:amod:3 red:ADJ:amod:3 coins:NOUN:dobj:10 "
            "and:CCONJ:cc:3 how:SCONJ:advmod:6 many:ADJ:amod:7 cards:NOUN:conj:3 "
            "did:AUX:aux:10 Jo:PROPN:nsubj:10 sell:VERB:ROOT:10 ?:PUNCT:punct:10",
            "dobj",
            10,
            2,
        ),
        (
            "How:SCONJ:advmod:1 many:ADJ:amod:2 coins:NOUN:dobj:9 did:AUX:aux:9 "
            "young:ADJ:amod:5 artists:NOUN:nsubj:9 and:CCONJ:cc:5 actors:NOUN:conj:5 "
            "each:DET:dep:9 sell:VERB:ROOT:9 ?:PUNCT:punct:9",
            "nsubj",
            9,
            4,
        ),
    ],
)
def test_nominal_question_preserves_shared_restriction(
    offline, spec, role, root, modifier
):
    _, _, _, doc = offline
    from scope_compose import questions

    q = doc(spec)
    q.tokens[7]["extra"].append([role, root])
    assert questions(q).licensed
    q.tokens[modifier]["extra"] = [["amod", 7]]
    blocked = questions(q)
    assert not blocked.licensed and blocked.kind == "shared_restriction"


def test_output_must_be_fresh(offline, tmp_path):
    from diagnose_scopes import save

    with pytest.raises(FileExistsError):
        save(tmp_path, {}, {}, {}, {})
