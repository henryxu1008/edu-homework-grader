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
        "insufficient->conflict": 8,
        "insufficient->equivalent": 8,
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


def test_output_must_be_fresh(offline, tmp_path):
    from diagnose_scopes import save

    with pytest.raises(FileExistsError):
        save(tmp_path, {}, {}, {}, {})
