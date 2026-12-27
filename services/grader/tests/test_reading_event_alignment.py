"""Paired, synthetic offline probes. Simulate unanimous model support, even on wrong answers."""

from collections import Counter
import json
from pathlib import Path

import pytest
from test_semantic_review import facts, finding, snapshot
from triad_sample import EXAMPLES, KINDS, archived_request

from edu_grader.contextual_reading import TextRange
from edu_grader.reading_dependencies import Document, _events, _fingerprint
from edu_grader.reading_event_alignment import _observations, _role, assess_event
from edu_grader.reading_facts import prepare_facts
from edu_grader.reading_role_review import review_roles, review_with_events
from edu_grader.semantic_review import content_for

pytest.importorskip("pint")
pytest.importorskip("number_parser")

SAMPLES = range(len(EXAMPLES) * len(KINDS))


def paired(index, full, verify=None):
    req, syntax = archived_request(index)
    _, baseline = snapshot(req.text, req.reading_material, req.rule, req.prompt)
    plan = prepare_facts(req, baseline)
    ids = list(range(1, len(plan.lines) + 1)) if full else [plan.points[0].path.anchor]
    findings = facts(finding(source_ids=ids))
    frozen = content_for(req, baseline)
    old, prior = review_roles(req, baseline, findings)
    assert review_with_events(req, baseline, findings) == (old, prior, None)
    new, _, (audit,) = review_with_events(req, baseline, findings, syntax)
    assert frozen == content_for(req, baseline)
    assert syntax.schema_version not in frozen
    assert "dependencies" not in new.model_dump()
    a, b = old.points[0], new.points[0]
    for field in ("checks", "source_quotes", "answer_quote", "previous_risks"):
        assert getattr(a.semantic, field) == getattr(b.semantic, field)
    assert set(a.risks) <= set(b.risks)
    if verify:
        verify(req, old)
        verify(req, new)
    return audit, not a.risks, not b.risks


def diagnostics(full, verify=None):
    counts = Counter()
    by_state = {kind: Counter() for kind in KINDS}
    for i in SAMPLES:
        decision, old, new = paired(i, full, verify)
        label = KINDS[i % len(KINDS)]
        by_state[label][decision.state] += 1
        positive = label == "supported"
        counts["samples"] += 1
        counts["correct_state"] += decision.state == label
        counts["prior_false_support"] += old and not positive
        counts["after_false_support"] += new and not positive
        counts["prior_positive_retained"] += old and positive
        counts["after_positive_retained"] += new and positive
    return dict(counts=counts, events_by_expected=by_state)


@pytest.mark.parametrize("index", SAMPLES)
def test_an_incomplete_tree_never_creates_a_positive_or_a_contradiction(index):
    label = KINDS[index % len(KINDS)]
    for full in (True, False):
        decision, old, new = paired(index, full)
        assert decision.state in (label, "insufficient")
        assert not new or old
        if decision.state == "conflict":
            assert not new
        if label == "supported":
            assert new == old


def test_unquoted_competing_fact_changes_only_the_strength_of_the_finding():
    # The other actor is present in the answer in both runs. Only the full
    # set of citations can show that this actor had a different quantity.
    full, _, _ = paired(1, True)
    short, _, _ = paired(1, False)
    assert (full.state, full.reason) == ("conflict", "other_event")
    assert (short.state, short.reason) == ("insufficient", "unbound_event")


def _double_object_reply(*, reversed_roles=False, wrong_count=False):
    # Retain the frozen "Daniel handed Eva several badges" dative parse.
    # Supply the numeral token and its lemma from the paired count example.
    req, syntax = archived_request(8)
    tokens = list(syntax.answer.tokens)
    if reversed_roles:
        tokens[0], tokens[2] = (
            tokens[0].model_copy(update={"lemma": tokens[2].lemma}),
            tokens[2].model_copy(update={"lemma": tokens[0].lemma}),
        )
    source = syntax.source
    value, _ = source.events[int(wrong_count)].counts[0]
    number = source.tokens[value]
    tokens[3] = tokens[3].model_copy(update={"dep": "nummod", "pos": "NUM", "lemma": number.lemma})
    words = [req.text[a.start : a.end] for a in tokens]
    words[3] = req.reading_material[number.start : number.end].lower()
    if reversed_roles:
        words[0], words[2] = words[2], words[0]
    req.text = " ".join(words[:-1]) + words[-1]
    start = 0
    for i, word in enumerate(words):
        start = req.text.index(word, start)
        tokens[i] = tokens[i].model_copy(update={"start": start, "end": start + len(word)})
        start += len(word)
    arcs = tuple(tokens)
    doc = Document(tokens=arcs, events=_events(arcs))
    syntax = syntax.model_copy(update={"answer": doc, "request_sha256": _fingerprint(req)})
    _, baseline = snapshot(req.text, req.reading_material, req.rule, req.prompt)
    return req, syntax, baseline, facts(finding(source_ids=[1, 2]))


def test_double_object_vs_prepositional_dative_preserves_prior_decision():
    req, syntax, baseline, findings = _double_object_reply()
    old, prior = review_roles(req, baseline, findings)
    assert old.points[0].semantic.status == "supported" and not old.points[0].risks
    new, reasons, (decision,) = review_with_events(req, baseline, findings, syntax)
    assert (decision.state, decision.reason) == ("insufficient", "link_form")
    assert new == old and reasons == prior


@pytest.mark.parametrize("change", ["reversed_roles", "wrong_count"])
def test_dative_alternation_cannot_hide_a_role_swap_or_wrong_amount(change):
    req, syntax, baseline, findings = _double_object_reply(**{change: True})
    new, _, (decision,) = review_with_events(req, baseline, findings, syntax)
    assert decision.reason != "link_form"
    assert new.points[0].risks


def test_count_matching_is_per_predicate_and_never_grants_credit():
    full = diagnostics(True)
    assert full["counts"] == {
        "samples": 18,
        "correct_state": 14,
        "prior_false_support": 2,
        "after_false_support": 0,
        "prior_positive_retained": 6,
        "after_positive_retained": 6,
    }
    assert full["events_by_expected"]["conflict"] == {"conflict": 4, "insufficient": 2}
    assert full["events_by_expected"]["supported"] == {"supported": 4, "insufficient": 2}
    short = diagnostics(False)
    assert short["events_by_expected"]["conflict"] == {"conflict": 1, "insufficient": 5}
    assert short["counts"]["after_false_support"] == 0


def test_unchanged_text_with_different_point_ids_is_not_a_legacy_fallback():
    req, syntax = archived_request()
    _, baseline = snapshot(req.text, req.reading_material, req.rule, req.prompt)
    req.rule.scoring_points[0].id = "new"
    with pytest.raises(ValueError, match="Dependency input"):
        review_with_events(req, baseline, facts(finding()), syntax)


def test_an_answer_span_or_source_fragment_cannot_drop_participants():
    req, syntax = archived_request()
    answer = TextRange(start=0, end=len(req.text))
    source = TextRange(start=0, end=len(req.reading_material))
    for quotes, claim in (
        ([source], TextRange(start=5, end=answer.end)),
        ([TextRange(start=5, end=source.end)], answer),
        ([], answer),
    ):
        result = assess_event(req, syntax, 0, source_quotes=quotes, answer_quote=claim)
        assert result.state == "insufficient"


def test_syntax_does_not_include_the_original_text_or_raw_lemmas():
    for index in SAMPLES:
        req, syntax = archived_request(index)
        data = syntax.model_dump_json()
        assert all(literal not in data for literal in (req.text, req.prompt, req.reading_material))
        for doc in (syntax.question, syntax.source, syntax.answer):
            assert all(isinstance(t.lemma, int) for t in doc.tokens)


def test_question_or_unconfirmed_auxiliary_is_not_a_factual_claim():
    req, syntax = archived_request()
    doc = syntax.answer
    quote = [TextRange(start=0, end=len(req.text))]
    assert _observations(doc, req.text, quote)
    assert not _observations(doc, req.text[:-1] + "?", quote)
    # Exercise the evidence filter with an auxiliary on the predicate.
    aux = doc.tokens[-1].model_copy(update={"dep": "aux", "pos": "AUX"})
    with_aux = doc.model_copy(update={"tokens": (*doc.tokens[:-1], aux)})
    assert not _observations(with_aux, req.text, quote)


def test_an_object_does_not_borrow_its_neighbours_recipient():
    _, syntax = archived_request(15)
    doc = syntax.source
    (event,) = doc.events
    assert len(event.objects) == 2
    # Provide a link without a provable unique attachment for this conjunct.
    shared = event.model_copy(update={"links": ((None, event.actor),)})
    assert all(_role(doc, shared, obj) is None for obj in shared.objects)


def test_missing_dependencies_do_not_trigger_a_parser_or_mutate_cached_inputs(monkeypatch):
    from edu_grader.contextual_reading import ContextParser

    monkeypatch.setattr(ContextParser, "__init__", lambda self: pytest.fail("unexpected parser"))
    req, _ = archived_request()
    _, baseline = snapshot(req.text, req.reading_material, req.rule, req.prompt)
    findings = facts(finding())
    before = (baseline.model_dump(), findings.model_dump())
    output, reasons, syntax = review_with_events(req, baseline, findings)
    assert syntax is None
    assert (output, reasons) == review_roles(req, baseline, findings)
    assert (baseline.model_dump(), findings.model_dump()) == before


if __name__ == "__main__":
    # Optional Core validation also runs entirely in memory. No server or weights.
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts"))
    from summarize_reading_semantics import checked

    print(
        json.dumps(
            {
                "protocol": "reading-dependencies-v1",
                "kind": "synthetic role contrasts, forced affirmative checks, no model predictions",
                "all_sentences": diagnostics(True, checked),
                "anchor_sentence": diagnostics(False, checked),
            },
            sort_keys=True,
            indent=2,
        )
    )
