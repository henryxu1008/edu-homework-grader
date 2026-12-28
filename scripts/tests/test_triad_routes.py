"""Independent, public synthetic probes for offline route hypotheses."""

from pathlib import Path
from types import SimpleNamespace

import pytest


@pytest.fixture
def study(monkeypatch):
    root = Path(__file__).resolve().parents[2]
    for folder in (
        "services/grader/src",
        "packages/processor-policy/src",
        "scripts",
        "scripts/tests",
    ):
        monkeypatch.syspath_prepend(str(root / folder))
    import path_frames
    import test_path_retrieval as examples
    import triad_routes

    def build(*clauses):
        return examples.document((path_frames, None), *clauses)

    return triad_routes, build, examples


def retrieve(study, doc, *, owners=None, frames=None, lexicon=(), links=()):
    routes, _, examples = study
    if frames is None:
        frames = list(routes.complete_roles(doc))
    rows = routes.extend(
        "Compare Inez and Pavel.",
        doc,
        owners or examples.OWNERS,
        frames,
        [],
        lexicon,
        links,
    )
    assert len(rows) == 2 and all(row["action"] == "teacher_review" for row in rows)
    return [row["path"] for row in rows]


def values(doc, paths):
    return [doc.literal(p["observation"]["anchor"]) if p else None for p in paths]


def test_gapped_object_requires_enhanced_edge_and_local_subject(study):
    routes, build, e = study
    clause = (
        "Inez operates Raven and Pavel Finch",
        e.OPERATE + " cc:1:CCONJ nsubj:5:PROPN conj:1:PROPN",
    )
    doc = build(clause, e.FINCH, e.RAVEN)
    assert not any(f.origin == "ellipsis" for f in routes.complete_roles(doc))
    doc.tokens[5]["extra"] = [["conj:and", 1]]
    (gap,) = [f for f in routes.complete_roles(doc) if f.origin == "ellipsis"]
    assert [doc.literal(a.span) for a in gap.args] == ["Pavel", "Finch"]
    assert doc.literal(gap.predicate) == "operates"
    assert values(doc, retrieve(study, doc)) == ["18", "23"]
    doc.tokens[4]["dep"] = "compound"
    assert not any(f.origin == "ellipsis" for f in routes.complete_roles(doc))


@pytest.mark.parametrize(
    "marker,dep,valid",
    [
        ("and", "cc", True),
        ("or", "cc", False),
        ("but", "cc", False),
        (",", "punct", False),
    ],
)
@pytest.mark.parametrize("prep", [False, True])
def test_enhanced_and_requires_the_overt_conjunction(study, marker, dep, valid, prep):
    routes, build, e = study
    if prep:
        clause = (
            f"Inez works at Raven {marker} Pavel at Finch",
            "nsubj:1:PROPN ROOT:1:VERB prep:1:ADP pobj:2:PROPN "
            f"{dep}:1:CCONJ conj:1:PROPN prep:5:ADP pobj:6:PROPN",
        )
    else:
        clause = (
            f"Inez operates Raven {marker} Pavel Finch",
            e.OPERATE + f" {dep}:1:CCONJ nsubj:5:PROPN conj:1:PROPN",
        )
    doc = build(clause)
    doc.tokens[5]["extra"] = [["conj:and", 1]]
    assert sum(f.origin == "ellipsis" for f in routes.complete_roles(doc)) == int(valid)


@pytest.mark.parametrize(
    "marker,dep,expected",
    [
        ("never", "neg:2:ADV", "23"),
        ("might", "aux:2:AUX", None),
        ("perhaps", "advmod:2:ADV", None),
        ("if", "mark:2:SCONJ", None),
    ],
)
def test_single_assertion_survives_local_negation_but_not_embedding(
    study, marker, dep, expected
):
    routes, build, e = study
    clause = (
        f"Inez {marker} operates Raven and Pavel manages Finch",
        f"nsubj:2:PROPN {dep} ROOT:2:VERB dobj:2:PROPN "
        "cc:2:CCONJ nsubj:6:PROPN conj:2:VERB dobj:6:PROPN",
    )
    doc = build(clause, e.RAVEN, e.FINCH)
    frames = [f for f in routes.complete_roles(doc) if f.line == 1]
    assert [doc.literal(f.predicate) for f in frames] == (
        ["manages"] if expected else []
    )
    assert values(doc, retrieve(study, doc)) == [None, expected]


def assignment(owner, label, verb="operates"):
    return (
        f"{owner} {verb} the {label} scanner",
        "nsubj:1:PROPN ROOT:1:VERB det:4:DET amod:4:ADJ dobj:1:NOUN",
    )


def test_same_sentence_does_not_make_different_actions_parallel(study):
    _, build, _ = study
    combined = (
        "Inez operates the red scanner and Pavel repairs the blue scanner",
        "nsubj:1:PROPN ROOT:1:VERB det:4:DET amod:4:ADJ dobj:1:NOUN cc:1:CCONJ "
        "nsubj:7:PROPN conj:1:VERB det:10:DET amod:10:ADJ dobj:7:NOUN",
    )
    assert retrieve(
        study, build(combined, reading("red", 18), reading("blue", 23))
    ) == [None, None]


def reading(label, number, head="machine"):
    return (
        f"The {label} {head} records {number} samples",
        "det:2:DET amod:2:ADJ nsubj:3:NOUN ROOT:3:VERB nummod:5:NUM dobj:3:NOUN",
    )


PAIR = (
    assignment("Inez", "red"),
    assignment("Pavel", "blue"),
    reading("blue", 23),
    reading("red", 18),
)


def test_parallel_descriptors_follow_the_owner_not_row_or_quantity_order(study):
    routes, build, e = study
    doc = build(*PAIR)
    frames = list(routes.complete_roles(doc))
    assert all(
        not r["path"]
        for r in routes.facts("Compare Inez and Pavel.", doc, e.OWNERS, frames, [])
    )
    paths = retrieve(study, doc, frames=frames)
    assert values(doc, paths) == ["18", "23"]
    assert [p["joins"][0]["method"] for p in paths] == ["descriptor"] * 2
    assert values(doc, retrieve(study, doc, owners=e.OWNERS[::-1])) == ["23", "18"]
    for i in range(len(frames)):
        assert retrieve(study, doc, frames=frames[:i] + frames[i + 1 :]) == [None, None]
    swapped = build(*PAIR[:2], reading("blue", 18), reading("red", 23))
    assert values(swapped, retrieve(study, swapped)) == ["23", "18"]


@pytest.mark.parametrize(
    "clauses",
    [
        (*PAIR[:2], reading("green", 23, "scanner"), reading("gold", 18, "scanner")),
        (PAIR[0], assignment("Pavel", "blue", "repairs"), *PAIR[2:]),
        (*PAIR, reading("blue", 7)),
        (*PAIR[:2], reading("red", 23), reading("red", 18)),
    ],
)
def test_no_bridge_from_shared_head_unrelated_predicates_or_rival_readings(
    study, clauses
):
    _, build, _ = study
    assert retrieve(study, build(*clauses)) == [None, None]


def test_same_reference_label_needs_distinct_uncontested_mentions(study):
    _, build, _ = study
    tags = "det:1:DET nsubj:2:ADJ ROOT:2:VERB nummod:4:NUM dobj:2:NOUN"
    doc = build(
        *PAIR[:2],
        ("The former records 18 samples", tags),
        ("The latter records 23 samples", tags),
    )

    def edge(head, tail):
        return SimpleNamespace(
            label="refers_to", head=doc.span([head]), tail=doc.span([tail])
        )

    red, blue = (doc.sentences[i][-1] for i in (0, 1))
    former, latter = (doc.sentences[i][1] for i in (2, 3))
    links = [edge(former, red), edge(latter, blue)]
    paths = retrieve(study, doc, links=links)
    assert values(doc, paths) == ["18", "23"]
    assert [p["joins"][0]["method"] for p in paths] == ["model_reference"] * 2
    assert retrieve(study, doc, links=links + [edge(former, blue)]) == [None, None]
    assert retrieve(study, doc, links=[edge(red, former), edge(blue, latter)]) == [
        None,
        None,
    ]
