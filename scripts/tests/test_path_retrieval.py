"""Candidate retrieval from synthetic token offsets, dependencies and role outputs."""

from pathlib import Path
from copy import deepcopy

import pytest


@pytest.fixture
def api(monkeypatch):
    root = Path(__file__).resolve().parents[2]
    for folder in ("services/grader/src", "packages/processor-policy/src", "scripts"):
        monkeypatch.syspath_prepend(str(root / folder))
    import path_frames
    import path_graph

    return path_frames, path_graph.propose


OWNERS = ("Inez", "Pavel")
OPERATE = "nsubj:1:PROPN ROOT:1:VERB dobj:1:PROPN"
RECORD = "nsubj:1:PROPN ROOT:1:VERB nummod:3:NUM dobj:1:NOUN"
FIRST = ("Inez operates Raven", OPERATE)
SECOND = ("Pavel operates Finch", OPERATE)
RAVEN = ("Raven records 18 samples", RECORD)
FINCH = ("Finch records 23 samples", RECORD)


def document(api, *clauses):
    """Use local head indices in fixtures and global indices in the document."""
    frames, _ = api
    text = ". ".join(sentence for sentence, _ in clauses) + "."
    offset = 0
    tokens = []
    for sent, (sentence, syntax) in enumerate(clauses):
        start = len(tokens)
        for word, tag in zip(sentence.split(), syntax.split(), strict=True):
            dep, head, pos = tag.split(":")
            assert text[offset : offset + len(word)] == word
            tokens.append(
                dict(
                    start=offset,
                    end=offset + len(word),
                    head=start + int(head),
                    dep=dep,
                    pos=pos,
                    lemma=word.lower(),
                    sent=sent,
                    extra=[],
                )
            )
            offset += len(word) + 1
        offset += 1
    return frames.Document(text, tokens, {})


def roles(api, doc, raw, pivot=1):
    frames, _ = api
    req = {"line": 1, "predicate": doc.span([pivot])}
    return frames.propbank(doc, [req], [raw])


def results(api, doc, frames=None, clusters=()):
    module, propose = api
    if frames is None:
        frames = list(module.dependency(doc))
    pair = list(propose(doc, OWNERS, frames, clusters))
    assert len(pair) == 2
    for route, reason in pair:
        assert (route is not None) == (reason == "retrieved")
    return pair


def test_distinct_offsets_and_duplicate_parses(api):
    doc = document(api, FIRST, SECOND, ("Finch records 18 samples", RECORD), RAVEN)
    generated, _ = roles(api, doc, "ARG-0: Inez | ARG-1: Raven")
    assert len(generated) == 1
    frames = list(api[0].dependency(doc)) + generated
    pair = results(api, doc, frames)
    for (route, reason), lines in zip(pair, [(1, 4), (2, 3)], strict=True):
        assert reason == "retrieved"
        assert tuple(step.line for step in route.steps) == lines
        assert [join.method for join in route.joins] == ["lemma"]
        assert doc.literal(route.number) == "18"
        assert route.number == doc.span([doc.sentences[lines[1] - 1][2]])


def test_competing_owners_cannot_share_one_number(api):
    doc = document(api, FIRST, ("Pavel operates Raven", OPERATE), RAVEN)
    assert results(api, doc) == [(None, "competing_owner")] * 2


@pytest.mark.parametrize(
    "clauses,reason",
    [
        ((FIRST, ("Inez operates Finch", OPERATE), RAVEN, FINCH), "multiple_values"),
        ((FIRST, ("Inez maintains Raven", OPERATE), RAVEN), "multiple_paths"),
        ((FIRST, FINCH), "missing"),
        ((RAVEN, FIRST), "missing"),
        (
            (FIRST, ("Raven records samples", "nsubj:1:PROPN ROOT:1:VERB dobj:1:NOUN")),
            "missing",
        ),
    ],
)
def test_ambiguous_or_broken_chain(api, clauses, reason):
    doc = document(api, *clauses)
    assert results(api, doc) == [(None, reason), (None, "missing")]


def test_no_cited_frames(api):
    doc = document(api, FIRST, RAVEN)
    assert results(api, doc, []) == [(None, "missing")] * 2


def test_negated_predicate_is_rejected_by_both_extractors(api):
    negated = (
        "Inez does not operate Raven",
        "nsubj:3:PROPN aux:3:AUX neg:3:PART ROOT:3:VERB dobj:3:PROPN",
    )
    doc = document(api, negated, RAVEN)
    generated, counts = roles(api, doc, "ARG-0: Inez | ARG-1: Raven", pivot=3)
    assert not generated and counts["nonasserted"] == 1
    assert results(api, doc) == [(None, "missing")] * 2


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "ARG-0: Inez | ARG-1: Heron",
        "ARG-0: Inez | ARG-1: Rave",
        "ARG-0: Inez | ARG-1: operates Raven",
        "ARG-0: Inez | ARG-1: Inez",
    ],
)
def test_generated_roles_require_grounded_distinct_spans(api, raw):
    doc = document(api, FIRST, RAVEN)
    generated, _ = roles(api, doc, raw)
    assert not generated


def test_repeated_mention_cannot_be_located_by_guessing(api):
    clause = (
        "Inez operates Raven beside Raven",
        OPERATE + " prep:1:ADP pobj:3:PROPN",
    )
    doc = document(api, clause)
    generated, _ = roles(api, doc, "ARG-0: Inez | ARG-1: Raven")
    assert not generated


def test_coreference_requires_an_unambiguous_pair_of_exact_mentions(api):
    pronoun_report = ("It records 18 samples", RECORD.replace("PROPN", "PRON"))
    doc = document(api, FIRST, pronoun_report)
    owner, machine, pronoun = (doc.span([i]) for i in (0, 2, 3))
    truncated = (pronoun[0], pronoun[1] - 1)
    for clusters in ([], [[owner, machine, pronoun]], [[machine, truncated]]):
        assert results(api, doc, clusters=clusters) == [(None, "missing")] * 2
    (route, reason), other = results(api, doc, clusters=[[machine, pronoun]])
    assert reason == "retrieved" and other == (None, "missing")
    assert route.joins[0].method == "coref"
    assert route.joins[0].mentions == (machine, pronoun)


COORDINATED = (
    "Inez operates Raven and Pavel manages Finch",
    OPERATE + " cc:1:CCONJ nsubj:5:PROPN conj:1:VERB dobj:5:PROPN",
)


@pytest.mark.parametrize("pivot", [1, 5])
def test_generated_roles_must_not_cross_conjoined_predicates(api, pivot):
    doc = document(api, COORDINATED, RAVEN, FINCH)
    generated, _ = roles(api, doc, "ARG-0: Inez | ARG-1: Finch", pivot=pivot)
    assert not generated


def test_separate_conjoined_predicates_keep_their_own_arguments(api):
    doc = document(api, COORDINATED, RAVEN, FINCH)
    generated = []
    for pivot, raw in [
        (1, "ARG-0: Inez | ARG-1: Raven"),
        (5, "ARG-0: Pavel | ARG-1: Finch"),
    ]:
        usable, _ = roles(api, doc, raw, pivot=pivot)
        assert len(usable) == 1
        generated.extend(usable)
    pair = results(api, doc, list(api[0].dependency(doc)) + generated)
    assert [doc.literal(route.number) for route, _ in pair] == ["18", "23"]


@pytest.mark.parametrize("origin", ["syntax", "propbank"])
def test_conjoined_subject_cannot_drop_the_second_owner(api, origin):
    clause = (
        "Inez and Pavel operate Raven",
        "nsubj:3:PROPN cc:0:CCONJ conj:0:PROPN ROOT:3:VERB dobj:3:PROPN",
    )
    doc = document(api, clause, RAVEN)
    frames = list(api[0].dependency(doc))
    if origin == "propbank":
        generated, _ = roles(api, doc, "ARG-0: Inez | ARG-1: Raven", pivot=3)
        frames = generated + [f for f in frames if f.line == 2]
    assert all(route is None for route, _ in results(api, doc, frames))


def test_gapped_prepositional_pair_needs_enhanced_dependency(api):
    clause = (
        "Inez works at Raven and Pavel at Finch",
        "nsubj:1:PROPN ROOT:1:VERB prep:1:ADP pobj:2:PROPN "
        "cc:1:CCONJ conj:1:PROPN prep:5:ADP pobj:6:PROPN",
    )
    doc = document(api, clause, RAVEN, FINCH)
    assert results(api, doc)[1] == (None, "missing")
    doc.tokens[5]["extra"] = [["conj:and", 1]]
    pair = results(api, doc)
    assert [doc.literal(route.number) for route, _ in pair] == ["18", "23"]
    assert pair[1][0].steps[0].origin == "ellipsis"


def test_conflicting_modifiers_cannot_join_through_a_generic_noun(api):
    owner = (
        "Inez operates a rotary scanner",
        "nsubj:1:PROPN ROOT:1:VERB det:4:DET amod:4:ADJ dobj:1:NOUN",
    )
    measure = (
        "A linear scanner records 18 samples",
        "det:2:DET amod:2:ADJ nsubj:3:NOUN ROOT:3:VERB nummod:5:NUM dobj:3:NOUN",
    )
    doc = document(api, owner, measure)
    assert results(api, doc) == [(None, "missing")] * 2


def test_other_owner_cannot_become_a_bridge_to_their_own_quantity(api):
    doc = document(
        api,
        FIRST,
        ("Raven assists Pavel", OPERATE),
        ("Pavel records 23 samples", RECORD),
    )
    assert results(api, doc)[0][0] is None


def test_bound_pair_round_trip_and_adversarial_substitutions(api):
    from path_facts import facts, rebind
    from path_audit import perturb

    doc = document(api, FIRST, SECOND, RAVEN, FINCH)
    frames = list(api[0].dependency(doc))
    question = "Compare Inez and Pavel."
    inputs = question, doc, OWNERS, frames, []
    output = facts(*inputs)
    a, b = rebind(output, *inputs)
    assert a.action == b.action == "teacher_review"
    assert a.path.observation.amounts[0].value == 18
    assert b.path.observation.amounts[0].value == 23
    assert question[slice(*a.question_mention)] == "Inez"
    for name in ("owner", "question_mention", "path", "slot"):
        altered = deepcopy(output)
        altered[0][name] = altered[1][name]
        with pytest.raises(ValueError):
            rebind(altered, *inputs)
    for name, value in (
        ("action", "credit"),
        ("schema_version", "old"),
        ("slot", False),
    ):
        altered = deepcopy(output)
        altered[0][name] = value
        with pytest.raises(ValueError):
            rebind(altered, *inputs)
    with pytest.raises(ValueError):
        rebind(output, question + "?", doc, OWNERS, frames, [])
    with pytest.raises(ValueError):
        rebind(output, question, doc, OWNERS, frames[:-1], [])
    probes = perturb(doc, OWNERS, frames, [])
    assert probes["abstained"] == probes["cuts"] == 4
    assert probes["slots"] == probes["stable"] == 2


def test_no_inference_from_empty_or_unresolved_slots(api):
    from path_facts import facts

    doc = document(api, FIRST, RAVEN)
    frames = list(api[0].dependency(doc))
    for owners in [("Inez", " "), ("Inez", "inez"), ("Inez",)]:
        with pytest.raises(ValueError):
            facts("Who?", doc, owners, frames, [])
    a, b = facts("Who?", doc, OWNERS, frames, [])
    assert a["question_mention"] is None
    assert b["retrieval"] == "missing" and b["path"] is None
    assert b["action"] == "teacher_review"


def test_shortened_mention_requires_unique_full_context(api):
    from path_facts import facts

    note = ("Blue samples arrived", "amod:1:ADJ nsubj:2:NOUN ROOT:2:VERB")
    doc = document(api, note, FIRST, RAVEN)
    frames = list(api[0].dependency(doc))
    old, new = doc.span([0, 1]), doc.span([9])

    def context(groups):
        return facts("Who?", doc, OWNERS, frames, groups)[0]["path"]["context"]

    assert context([[old, new]]) == [
        dict(line=1, reference=list(new), antecedent=list(old))
    ]
    assert not context([[old, new], [doc.span([1]), new]])
    assert not context([[old, (new[0], new[1] - 1)]])
    assert not context([])


@pytest.mark.parametrize(
    "theme,scope,tail,expected",
    [
        ("ARG-1", "ARG-M-LOC", "", True),
        ("ARG-1", "ARG-M-TMP", "", True),
        ("ARG-0", "ARG-M-LOC", "", False),
        ("ARG-1", "ARG-M-MNR", "", False),
        ("ARG-1", "ARG-M-LOC", " | ARG-0: absent", False),
    ],
)
def test_contextual_measurement_must_retain_the_subject(
    api, theme, scope, tail, expected
):
    doc = document(
        api,
        FIRST,
        (
            "At Raven the depth reached 18 meters",
            "prep:4:ADP pobj:0:PROPN det:3:DET nsubj:4:NOUN ROOT:4:VERB nummod:6:NUM dobj:4:NOUN",
        ),
    )
    req = dict(line=2, predicate=doc.span([7]))
    raw = f"{scope}: At Raven | {theme}: the depth | ARG-2: 18 meters" + tail
    extra, _ = api[0].propbank(doc, [req], [raw])
    assert results(api, doc)[0][0] is None
    route = results(api, doc, list(api[0].dependency(doc)) + extra)[0][0]
    assert bool(route) == expected
    if route:
        assert doc.literal(route.steps[-1].remaining[0].span) == "the depth"


@pytest.mark.parametrize("include_extra", [True, False])
@pytest.mark.parametrize(
    "words,tags,role",
    [
        ("for Pavel", "prep:4:ADP pobj:7:PROPN", "ARG-3"),
        ("to 23 meters", "prep:4:ADP nummod:9:NUM pobj:7:NOUN", "ARG-M-GOL"),
    ],
)
def test_omitted_actor_or_second_quantity_in_scoped_frame(
    api, words, tags, role, include_extra
):
    doc = document(
        api,
        FIRST,
        (
            "At Raven the depth rose 18 meters " + words,
            "prep:4:ADP pobj:0:PROPN det:3:DET nsubj:4:NOUN ROOT:4:VERB nummod:6:NUM dobj:4:NOUN "
            + tags,
        ),
    )
    req = dict(line=2, predicate=doc.span([7]))
    raw = "ARG-M-LOC: At Raven | ARG-1: the depth | ARG-2: 18 meters"
    if include_extra:
        raw += f" | {role}: {words}"
    extra, _ = api[0].propbank(doc, [req], [raw])
    assert extra
    assert results(api, doc, list(api[0].dependency(doc)) + extra)[0][0] is None


def test_third_party_cannot_disappear_from_measured_event(api):
    doc = document(
        api,
        FIRST,
        ("Mila records 18 samples at Raven", RECORD + " prep:1:ADP pobj:4:PROPN"),
    )
    assert results(api, doc)[0][0] is None


def test_cannot_traverse_a_comparison_back_to_its_active_subject(api):
    doc = document(api, ("Raven outperforms Inez", OPERATE), RAVEN)
    assert results(api, doc)[0][0] is None


def test_same_pronoun_with_multiple_antecedents_is_not_a_unique_edge(api):
    doc = document(
        api,
        FIRST,
        ("Mila operates Finch", OPERATE),
        ("It records 18 samples", RECORD.replace("PROPN", "PRON")),
    )
    a, b, it = [doc.span([i]) for i in (2, 5, 6)]
    assert results(api, doc, clusters=[[a, it], [b, it]]) == [(None, "missing")] * 2


def test_shared_compound_is_not_a_common_head(api):
    doc = document(
        api,
        (
            "Inez operates a Raven scanner",
            "nsubj:1:PROPN ROOT:1:VERB det:4:DET compound:4:PROPN dobj:1:NOUN",
        ),
        (
            "A Raven pump records 18 samples",
            "det:2:DET compound:2:PROPN nsubj:3:NOUN ROOT:3:VERB nummod:5:NUM dobj:3:NOUN",
        ),
    )
    assert results(api, doc) == [(None, "missing")] * 2


@pytest.mark.parametrize("omit_actor", [True, False])
def test_instrument_cannot_hide_a_competing_subject(api, omit_actor):
    doc = document(
        api,
        FIRST,
        ("Pavel records 23 samples with Raven", RECORD + " prep:1:ADP pobj:4:PROPN"),
    )
    frames = list(api[0].dependency(doc))
    if omit_actor:
        srl, _ = api[0].propbank(
            doc,
            [dict(line=2, predicate=doc.span([4]))],
            ["ARG-1: 23 samples | ARG-M-MNR: with Raven"],
        )
        assert srl
        frames = [f for f in frames if f.line == 1] + srl
    assert results(api, doc, frames)[0][0] is None


@pytest.mark.parametrize("item", ["blue rotary scanner", "red rotary pump"])
def test_last_shared_adjective_or_truncated_role_is_insufficient(api, item):
    doc = document(
        api,
        (
            "Inez operates the red rotary scanner",
            "nsubj:1:PROPN ROOT:1:VERB det:5:DET amod:5:ADJ amod:5:ADJ dobj:1:NOUN",
        ),
        (
            "The " + item + " records 18 samples",
            "det:3:DET amod:3:ADJ amod:3:ADJ nsubj:4:NOUN ROOT:4:VERB nummod:6:NUM dobj:4:NOUN",
        ),
    )
    extra, _ = roles(api, doc, "ARG-0: Inez | ARG-1: scanner")
    assert extra
    assert not roles(api, doc, "ARG-0: Inez | ARG-1: rotary")[0]
    assert (
        results(api, doc, list(api[0].dependency(doc)) + extra)
        == [(None, "missing")] * 2
    )
