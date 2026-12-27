"""Independent controls for local differences. No historical answers in CI."""

import json
from pathlib import Path

import pytest


@pytest.fixture
def pilot(monkeypatch):
    root = Path(__file__).resolve().parents[2]
    for p in (
        "scripts",
        "apps/api/src",
        "services/generator/src",
        "services/grader/src",
        "packages/processor-policy/src",
    ):
        monkeypatch.syspath_prepend(str(root / p))
    import diagnose_operands

    return diagnose_operands


@pytest.fixture
def docs(pilot):
    cases = json.loads((pilot.FIXTURES / "operand_controls_v1.json").read_bytes())
    texts = sorted({c[k] for c in cases for k in ("source", "answer")})
    data = pilot.load(pilot.FIXTURES / "operand_syntax_v1.json", texts, pilot.SYNTAX)
    return {t: pilot.Document(t, tokens, {}) for t, tokens in data.items()}


def test_frozen_controls(pilot):
    cases = list(pilot.synthetic())
    assert len({r["id"] for r in cases}) == len(cases) == 16
    assert all(r["state"] == r["expected"] for r in cases)
    assert sum(c["state"] == "supported" for c in cases) == 5
    assert sum(c["state"] == "conflict" for c in cases) == 5


def test_same_six_fields_can_mask_a_wrong_direction(pilot, docs):
    # The purported extraction stays fixed. A reviewer must check the claim
    # against its own text even when both model answers are identical.
    left = ("Ashford", "3 meters", "delta", "meter", "Belmont", "3")
    a = docs["Ashford is 3 meters above Belmont."]
    u = pilot.extract(a, left[1])
    for word, expected in [("below", "supported"), ("above", "conflict")]:
        b = docs[f"Belmont is 3 meters {word} Ashford."]
        v = pilot.extract(b, left[1])
        assert pilot.assess(left[0], left[4], a, b, u, v) == expected
        assert b.literal(v.subject) == left[4]
        assert b.literal(v.baseline) == left[0]


@pytest.mark.parametrize(
    "field,value",
    [
        ("document_sha256", "0" * 64),
        ("subject", (0, 2)),
        ("predicate", (7, 10)),
        ("quantity", (0, 5)),
        ("operator", (0, 3)),
        ("baseline", (0, 7)),
        ("direction", -1),
        ("magnitude", "300"),
        ("unit", "kilogram"),
        ("citation", (0, 2)),
    ],
)
def test_every_field_requires_rebinding(pilot, docs, field, value):
    d = docs["Ashford is 3 meters above Belmont."]
    u = pilot.extract(d, "3 meters")
    assert u == type(u).model_validate_json(u.model_dump_json())
    v = u.model_copy(update={field: value})
    assert pilot.assess("Ashford", "Belmont", d, d, u, v) == "insufficient"


@pytest.mark.parametrize(
    "old,new,lemma",
    [
        ("above", "below", "above"),
        ("is", "was", "be"),
        ("taller", "higher", "high"),
        ("taller", "lower", "low"),
    ],
)
def test_no_direction_from_stale_prep_tense_or_another_axis(
    pilot, docs, old, new, lemma
):
    if old == "taller":
        text, owner, base, q = (
            "Maya is 12 centimeters taller than Leon.",
            "Maya",
            "Leon",
            "12 centimeters",
        )
    else:
        text, owner, base, q = (
            "Ashford is 3 meters above Belmont.",
            "Ashford",
            "Belmont",
            "3 meters",
        )
    a = docs[text]
    offset = text.index(old)
    delta = len(new) - len(old)
    changed = [
        dict(
            t,
            lemma=lemma if t["start"] == offset else t["lemma"],
            start=t["start"] + delta * (t["start"] > offset),
            end=t["end"] + delta * (t["end"] > offset),
        )
        for t in a.tokens
    ]
    b = pilot.Document(text.replace(old, new), changed, {})
    assert (
        pilot.assess(owner, base, a, b, pilot.extract(a, q), pilot.extract(b, q))
        == "insufficient"
    )


def test_evidence_offsets_and_wrong_role(pilot, docs):
    a = docs["Ashford is 3 meters above Belmont."]
    u = pilot.extract(a, "3 meters")
    assert [
        a.literal(s)
        for s in (u.subject, u.predicate, u.quantity, u.operator, u.baseline)
    ] == ["Ashford", "is", "3 meters", "above", "Belmont"]
    assert pilot.assess("Iris", "Belmont", a, a, u, u) == "insufficient"
    assert pilot.extract(a, "3") is None
    assert pilot.extract(a, "meters") is None


def test_legacy_receipt_must_match_before_reading_inputs(pilot, tmp_path):
    bad = tmp_path / "bad.zip"
    bad.write_bytes(b"changed")
    with pytest.raises(ValueError, match="digest mismatch"):
        pilot.replay(None, None, bad)


def test_same_sentence_is_measured_over_all_occurrences(pilot):
    from operand_audit import _sentences

    d = pilot.Document(
        "Kai. Kaito ran. KAI ran.",
        [
            dict(start=a, end=b, sent=s, head=i)
            for i, (a, b, s) in enumerate(
                [(0, 3, 0), (5, 10, 1), (11, 14, 1), (16, 19, 2), (20, 23, 2)]
            )
        ],
        {},
    )
    assert _sentences(d, "Kai") == {0, 2}
    assert _sentences(d, "Kai") & _sentences(d, "ran") == {2}
    assert not _sentences(d, "")
