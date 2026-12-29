"""Regression tests for the separate post-reveal development and archive paths."""

from copy import deepcopy
import pytest


@pytest.fixture
def tools(monkeypatch):
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    for p in (
        "scripts",
        "scripts/tests",
        "services/grader/src",
        "apps/api/src",
        "services/generator/src",
        "packages/processor-policy/src",
    ):
        monkeypatch.syspath_prepend(str(root / p))
    import kernel_study as study
    from test_triad_claims import document

    return study, lambda spec: document(study, spec)


def test_frozen_and_development_are_separate(tools):
    study, _ = tools
    counts, traces = study.controls()
    assert counts["questions"] == 16 and len(traces) == 96
    assert counts["changed"] == {
        "insufficient->equivalent": 4,
        "insufficient->conflict": 6,
    }
    for row in traces:
        for key in ("first", "development"):
            assert row[key]["action"] == "teacher_review"
            assert row[key]["state"] in ("insufficient", row["expected"])
    assert counts["development"] == {
        "equivalent->equivalent": 19,
        "equivalent->insufficient": 13,
        "conflict->conflict": 21,
        "conflict->insufficient": 4,
        "insufficient->insufficient": 39,
    }


@pytest.mark.parametrize("change", ["name", "preposition", "omitted", "common", "same"])
def test_named_oblique_and_entity_type(tools, change):
    study, doc = tools
    q = doc(
        "What:PRON:dobj:3 did:AUX:aux:3 Ali:PROPN:nsubj:3 photograph:VERB:ROOT:3 in:ADP:prep:3 Rome:PROPN:pobj:4 ?:PUNCT:punct:3"
    )
    q.tokens[1]["lemma"] = "do"

    def statement(case):
        start = "Ali:PROPN:nsubj:1 photographed:VERB:ROOT:1 "
        obj = (
            "a:DET:det:3 rose:NOUN:dobj:1 "
            if case == "common"
            else "Rose:PROPN:dobj:1 "
        )
        prep = "from" if case == "preposition" else "in"
        city = "Paris" if case == "name" else "Rome"
        end = (
            ""
            if case == "omitted"
            else f"{prep}:ADP:prep:1 {city}:PROPN:pobj:{2 + len(obj.split())} "
        )
        d = doc(start + obj + end + ".:PUNCT:punct:1")
        d.tokens[1]["lemma"] = "photograph"
        return d

    result = study.project(q, statement("same"), statement(change))
    assert result["state"] == ("equivalent" if change == "same" else "insufficient")
    assert any(a["role"] == "oblique:in" for a in result["question"]["arguments"])


def test_contraction_preserves_offsets_and_dependencies(tools):
    _, doc = tools
    from kernel_views import compound

    d = doc(
        "Ana:PROPN:nsubj:1 sold:VERB:ROOT:1 twenty:NUM:compound:3 one:NUM:nummod:4 bags:NOUN:dobj:1"
    )
    before = deepcopy(d.tokens)
    view = compound(d)
    assert d.tokens == before and len(view.tokens) == 4
    assert view.literal(view.span([2])) == "twenty one"
    assert view.tokens[2]["head"] == 3 and view.tokens[3]["head"] == 1
    d.tokens[2]["head"] = 4
    assert compound(d) is d


@pytest.mark.parametrize(
    "case", ["different_event", "different_amount", "ambiguous", "same", "same_slot"]
)
def test_amr_requires_same_frame_and_distinct_roles(tools, case):
    study, doc = tools
    d = doc("bird:NOUN:nsubj:1 laid:VERB:ROOT:1 3:NUM:nummod:3 eggs:NOUN:dobj:1")
    triples = [
        ("e", ":instance", "lay-01"),
        ("a", ":instance", "bird"),
        ("b", ":instance", "egg"),
        ("e", ":ARG0", "a"),
        ("b", ":quant", "5" if case == "different_amount" else "3"),
        (
            "x" if case == "different_event" else "e",
            ":ARG0" if case == "same_slot" else ":ARG1",
            "b",
        ),
    ]
    if case == "ambiguous":
        triples.extend(
            [("x", ":instance", "lay-01"), ("x", ":ARG0", "a"), ("x", ":ARG1", "b")]
        )
    hit = study.bound_frame(d, d.span([0]), d.span([2]), triples)
    assert bool(hit) == (case == "same")


def test_copula_head_is_distinct_from_governor(tools):
    _, doc = tools
    from kernel_heads import propose

    d = doc(
        "flag:NOUN:nsubj:1 is:AUX:ROOT:1 3:NUM:nummod:3 meters:NOUN:npadvmod:4 above:ADP:prep:1 gate:NOUN:pobj:4"
    )
    d.tokens[1]["lemma"] = "be"
    h = propose(
        d,
        {"scopes": [{"members": list(range(6))}]},
        dict(owner=d.span([0]), number=d.span([2]), predicate=d.span([1]), side=0),
        {},
    )
    assert h["predicate"] == d.span([4]) and h["governor"] == d.span([1])
    assert h["measure"] == d.span([3]) and h["role"] == "attribute_holder"


def test_nonmatching_path_rejected(tools):
    _, doc = tools
    from kernel_paths import audit_routes

    d = doc("ran:VERB:ROOT:0")
    with pytest.raises(ValueError, match="Crossed"):
        audit_routes(d, d, d, {"question_sha256": "changed"}, {}, [], {})


def test_annotation_integrity(tools):
    study, doc = tools
    d = doc("bird:NOUN:nsubj:1 laid:VERB:ROOT:1 3:NUM:nummod:3 eggs:NOUN:dobj:1")
    c = dict(
        side=0,
        owner=[0, 4],
        number=[10, 11],
        predicate=[5, 9],
        role="actor",
        sign=0,
        measure=[12, 16],
        base=None,
    )

    def parse(claims):
        return study.labels(
            [dict(id=1, answer=d.text)], [dict(id=1, claims=claims)], {d.text: d.tokens}
        )

    assert parse([c])[(1, 0)] == c
    for claims in ([c, c], [dict(c, owner=[1, 3])], [dict(c, sign=2)]):
        with pytest.raises(ValueError):
            parse(claims)


def test_archive_and_point_order_fail_closed(tools, tmp_path):
    from diagnose_kernel import save, point_audit

    with pytest.raises(FileExistsError):
        save(tmp_path, {}, {}, {}, {})
    results = [dict(index=0, graph=dict(state="insufficient"))]
    with pytest.raises(ValueError, match="prior point"):
        point_audit(
            results,
            {0: dict(points=1, residual=[], kind="standard")},
            [dict(index=0, slot=1, action="teacher_review")],
        )
