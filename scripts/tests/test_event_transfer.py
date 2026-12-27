"""Small hand-tagged controls for the event-to-contrast projection."""

from pathlib import Path
import re

import pytest


@pytest.fixture
def tool(monkeypatch):
    for module in ("scipy.optimize", "pint", "number_parser"):
        pytest.importorskip(module)
    root = Path(__file__).resolve().parents[2]
    for folder in (
        "scripts",
        "apps/api/src",
        "services/grader/src",
        "services/generator/src",
        "packages/processor-policy/src",
    ):
        monkeypatch.syspath_prepend(str(root / folder))
    import event_transfer

    return event_transfer


def _tree(text, spec):
    result = []
    for m, desc in zip(re.finditer(r"\w+|[.]", text), spec.split(), strict=True):
        pos, dep, head, lemma = desc.split("/")
        result.append(
            dict(
                start=m.start(),
                end=m.end(),
                pos=pos,
                dep=dep,
                head=int(head),
                lemma=lemma,
                sent=0,
                extra=[],
            )
        )
    return result


LINE = "Ada mended 4 nets"
TREE = "PROPN/nsubj/1/Ada VERB/ROOT/1/mend NUM/nummod/3/4 NOUN/dobj/1/net"
EVENT = ("Ada", "mended", "4", "nets", "")


@pytest.mark.parametrize(
    "field,wrong", [(0, "A"), (1, "mend"), (2, "8"), (3, "net"), (4, "night")]
)
def test_missing_or_partial_role_cannot_borrow_target(tool, field, wrong):
    event = list(EVENT)
    event[field] = wrong
    assert not tool._project(LINE, _tree(LINE, TREE), [tuple(event)])


def test_rate_keeps_observed_denominator(tool):
    text = LINE + " per hour"
    tokens = _tree(text, TREE + " ADP/prep/1/per NOUN/pobj/4/hour")
    assert not tool._project(text, tokens, [EVENT])
    [(index, fact)] = tool._project(text, tokens, [EVENT[:-1] + ("hour",)])
    assert index == 0
    assert fact.amount == "4 nets per hour"
    assert fact.identity == ("ada", "net", "mend")


def test_explicit_qualifier_cannot_match_other_scope(tool):
    text = LINE + " at dusk"
    tokens = _tree(text, TREE + " ADP/prep/1/at NOUN/pobj/4/dusk")
    [(_, fact)] = tool._project(text, tokens, [EVENT[:-1] + ("dusk",)])
    target = tool.Fact("Ada", "net", "mend at noon", "4 nets")
    assert tool._match([target], [()], [fact])[0].state == "insufficient"
    assert not tool._project(text, tokens, [EVENT])


def test_missing_indirect_recipient_abstains(tool):
    text = LINE + " for Bo"
    tokens = _tree(text, TREE + " ADP/prep/1/for PROPN/pobj/4/Bo")
    assert not tool._project(text, tokens, [EVENT])


def test_aliases_and_equal_role_ties_are_independent_of_amount(tool):
    first = tool.Fact("guide", "net", "mend", "4 nets")
    second = tool.Fact("guide", "net", "mend", "10 nets")
    targets = [tool.Fact("Ada", "net", "mend", "4 nets")]
    assert tool._match(targets, [("guide",)], [first])[0].state == "supported"
    verdict = tool._match(targets, [("guide",)], [first, second])[0]
    assert verdict.state == "insufficient"
    assert verdict.reason == "ambiguous"


def test_permutations_unsupported_cases_and_label_isolation(tool, monkeypatch):
    text = LINE + " and Roy mended 8 nets"
    tokens = _tree(
        text,
        TREE
        + " CCONJ/cc/1/and PROPN/nsubj/6/Roy VERB/conj/1/mend NUM/nummod/8/8 NOUN/dobj/6/net",
    )
    points = [
        dict(owner=name, item="net", action="mend", amount="4 nets", lines=[1])
        for name in ("Ada", "Roy")
    ]
    answer = dict(text=text, kind="test", states=["supported", "conflict"])
    group = dict(id="sample", points=points, passage=[LINE], answers=[answer])
    monkeypatch.setattr(tool, "contrasts", lambda: [group])
    syntax = {text: tokens, LINE: _tree(LINE, TREE)}
    by_text = {
        text: [
            ("Roy", "mended", "8", "nets", ""),
            EVENT,
            ("Roy", "mended", "4", "nets", ""),
        ]
    }
    metrics, [trace] = tool.evaluate(by_text, syntax)
    assert (
        metrics["raw_events"],
        metrics["accepted_events"],
        metrics["rejected_events"],
    ) == (3, 2, 1)
    assert metrics["correct"] == 2 and metrics["exact"] == 1
    assert [v["observation"] for v in trace["outcomes"]] == [1, 0]
    answer.update(kind="new", states=["conflict", "supported"])
    other, [modified] = tool.evaluate(by_text, syntax)
    assert trace["outcomes"] == modified["outcomes"]
    assert other["false_support"] == other["false_conflict"] == 1
    missing, [absent] = tool.evaluate({}, syntax)
    assert missing["accepted_events"] == 0
    assert all(v["state"] == "insufficient" for v in absent["outcomes"])
