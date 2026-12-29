"""Public development trees only. No private labels, model or endpoint."""

from copy import deepcopy
from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path
from types import SimpleNamespace
import pytest


@pytest.fixture
def study(monkeypatch):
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
    from capture_multifact_syntax import load
    import kernel_graph as m

    folder = root / "scripts/tests/fixtures"

    def read(key):
        return (folder / f"kernel_{key}_v1.json").read_bytes().replace(b"\r\n", b"\n")

    texts = json.loads(read("texts"))
    assert (
        sha256(read("texts")).hexdigest()
        == "06db33fea2c4652ac422e2fe5b5f30fafed5b3f90c3ce410486d7e7a0ec2c1ab"
    )
    syntax = load(
        SimpleNamespace(read_bytes=lambda: read("syntax")),
        texts,
        "3ac66a55a33cf01867a7ad0c1ea78520e7088da7ff1e5c94cf3ee75a118e459c",
    )

    def doc(i):
        return m.Document(texts[i], deepcopy(syntax[texts[i]]), {})

    return m, doc


@pytest.mark.parametrize(
    "q,s,a,state",
    [
        (8, 20, 0, "equivalent"),
        (8, 0, 20, "equivalent"),
        (7, 1, 2, "equivalent"),
        (7, 2, 14, "equivalent"),
        (7, 14, 1, "equivalent"),
        (7, 14, 0, "insufficient"),
        (6, 17, 18, "equivalent"),
        (3, 17, 18, "equivalent"),
        (6, 17, 16, "conflict"),
        (3, 16, 16, "insufficient"),
        (4, 15, 15, "equivalent"),
        (3, 17, 15, "insufficient"),
        (5, 19, 19, "equivalent"),
        (9, 11, 11, "equivalent"),
        (9, 11, 10, "insufficient"),
        (9, 10, 11, "insufficient"),
        (21, 13, 13, "equivalent"),
        (21, 13, 12, "insufficient"),
        (22, 12, 12, "insufficient"),
        (7, 20, 20, "insufficient"),
        (8, 20, 1, "insufficient"),
    ],
)
def test_complete_projections(study, q, s, a, state):
    m, doc = study
    r = m.evaluate(doc(q), doc(s), doc(a))
    assert r["state"] == state and r["action"] == "teacher_review"
    assert not r["question"] or r["question"]["value"] is None
    assert r["source_sha256"] == m.digest(doc(s).text)


@pytest.mark.parametrize(
    "field",
    [
        "owner",
        "item",
        "recipient",
        "predicate",
        "tense",
        "amount",
        "reverse",
        "qualifier",
        "duplicate",
    ],
)
def test_reject_wrong_role_before_comparing_value(study, field):
    m, doc = study
    query = doc(7)
    q = m.timed(query, m._query(query))
    source = m.segments(doc(2))[0][0]
    other = replace(source, value="7")
    if field in ("owner", "item", "recipient"):
        other = replace(
            other,
            arguments=tuple(
                replace(a, identity=("other",)) if a.role == field else a
                for a in other.arguments
            ),
        )
    if field == "reverse":
        other = replace(
            other,
            arguments=tuple(
                replace(
                    a,
                    role={"owner": "recipient", "recipient": "owner"}.get(
                        a.role, a.role
                    ),
                )
                for a in other.arguments
            ),
        )
    if field == "qualifier":
        other = replace(
            other,
            arguments=other.arguments
            + (m.Argument("denominator", ("month",), (0, 4)),),
        )
    if field == "predicate":
        other = replace(other, predicate="receive")
    if field == "tense":
        other = replace(other, tense="present")
    if field == "duplicate":
        assert m.decide(q, (source, other), (other,)) == (
            "insufficient",
            "source_ambiguous",
        )
        return
    assert m.decide(q, (source,), (other,))[0] == (
        "conflict" if field == "amount" else "insufficient"
    )


@pytest.mark.parametrize(
    "axis,expected", [("inside", "insufficient"), ("above", "equivalent")]
)
def test_only_certified_inverse(study, axis, expected):
    m, doc = study
    q = replace(m.timed(doc(3), m._query(doc(3))), predicate=axis)
    src = replace(m.segments(doc(17))[0][0], predicate=axis)
    rev = tuple(
        replace(a, role={"owner": "baseline", "baseline": "owner"}.get(a.role, a.role))
        for a in src.arguments
    )
    assert (
        m.decide(q, (src,), (replace(src, direction=-1, arguments=rev),))[0] == expected
    )


@pytest.mark.parametrize("text", ["hour shifts", "meter sticks", "liter bottles"])
def test_measured_unit_must_not_hide_referent(study, text):
    m, _ = study
    assert not m._shape(text)


@pytest.mark.parametrize(
    "word,changed", [("gate", "gates"), ("flag", "flags"), ("is", "was")]
)
def test_restrictive_entity_and_tense(study, word, changed):
    m, doc = study
    d = doc(17)
    # Keep the singular lemma. Only the surface changes.
    start = d.text.index(word)
    old_end = start + len(word)
    diff = len(changed) - len(word)
    for t in d.tokens:
        if t["start"] >= old_end:
            t["start"] += diff
        if t["end"] >= old_end:
            t["end"] += diff
    other = m.Document(d.text.replace(word, changed), d.tokens, {})
    assert m.evaluate(doc(3), doc(17), other)["state"] == "insufficient"


def test_extra_qualifier_is_a_competitor(study):
    m, doc = study
    q = m.timed(doc(8), m._query(doc(8)))
    s = m.segments(doc(20))[0][0]
    other = replace(
        s, arguments=s.arguments + (m.Argument("recipient", ("lee",), (0, 3)),)
    )
    assert m.decide(q, (other, s), (s,)) == ("insufficient", "source_ambiguous")


def test_preserve_fact_without_approving_partial_passage(study):
    m, doc = study
    a, b = doc(20), doc(22)

    def shift(t):
        return dict(
            t,
            head=t["head"] + len(a.tokens),
            sent=1,
            start=t["start"] + 1 + len(a.text),
            end=t["end"] + 1 + len(a.text),
        )

    s = m.Document(a.text + " " + b.text, a.tokens + list(map(shift, b.tokens)), {})
    t = m.evaluate(doc(8), s, doc(20))
    assert len(t["source"]) == len(t["source_gaps"]) == 1
    assert t["state"] == "insufficient"


def test_cyclic_evidence_is_rejected(study):
    m, doc = study
    invalid = doc(20)
    invalid.tokens[0]["head"] = 0
    with pytest.raises(ValueError):
        m.evaluate(doc(8), doc(20), invalid)
