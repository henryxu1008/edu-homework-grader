"""Fixed public synthetic projection and counterfactual paired evidence checks."""

from hashlib import sha256
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def study(monkeypatch):
    for base in (
        "scripts",
        "apps/api/src",
        "services/grader/src",
        "services/generator/src",
        "packages/processor-policy/src",
    ):
        monkeypatch.syspath_prepend(str(ROOT / base))
    import diagnose_events

    return diagnose_events


def test_published_projection_replays_without_any_weights(study):
    pytest.importorskip("scipy.optimize")
    receipt = json.loads((ROOT / "docs/examples/reading-events-v1.json").read_bytes())
    raw = (
        (ROOT / "scripts/tests/fixtures/reading_events_snapshot_v1.json")
        .read_bytes()
        .replace(b"\r\n", b"\n")
    )
    assert sha256(raw).hexdigest() == receipt["study"]["files"]["synthetic.json"]
    data = json.loads(raw)
    cases = study.event_inputs.freeze()
    texts = [c["text"] for c in cases]
    assert data["gold_sha256"] == study.event_inputs.FIXTURE_SHA256
    assert set(data["syntax"]) == set(texts)
    assert set(data["rows"]) == set(study.ENGINES)
    assert data["sources"] == {k: study.PINS[k] for k in (*study.ENGINES, "basic")}
    rows = {k: study.index(value, texts) for k, value in data["rows"].items()}
    result = study.annotated(cases, rows, data["syntax"])
    assert result == receipt["study"]["annotated"]
    assert result["qwen"]["raw"]["hit_events"] == 26
    for engine in result.values():
        assert engine["checked_with_agreement"]["nonassertion_outputs"] == 0
        assert engine["with_agreement"]["ambiguous_linked"] == 0
        assert engine["with_agreement"]["hit_links"] == 7


def test_reject_reordered_and_missing_predictions(study):
    rows = [dict(text=t, events=[], links=[]) for t in ("left", "right")]
    for changed in (rows[::-1], rows[:1], rows[:1] * 2):
        with pytest.raises(ValueError):
            study.index(changed, ["left", "right"])


def test_corrupt_input_or_existing_output_never_runs_an_extractor(study, tmp_path):
    with pytest.raises(FileExistsError):
        study.replay(None, None, None, None, tmp_path)
    (tmp_path / "gliner.json").write_bytes(b"{}")
    with pytest.raises(ValueError, match="digest"):
        study.captured(tmp_path, [])


@pytest.mark.parametrize(
    "bad", ["NaN", "1/0", "3**2", "1e100", "2.3.4", "4/3/2", "2" * 50, ""]
)
def test_invalid_numeric_output_cannot_agree(study, bad):
    assert study.event_pairs.number(bad) is None


def test_signed_direction_is_part_of_the_comparison(study):
    assert study.event_pairs.number("-0.5") == study.event_pairs.number("-1/2")
    assert study.event_pairs.number("-2") != study.event_pairs.number("2")


def test_separate_slots_cannot_reuse_one_measurement(study):
    text = "Ira and Jan carried 5 books."
    event = ["Ira", "5 books", "count", "book", "", "5"]
    other = ["Jan", *event[1:]]
    assert list(study.event_pairs._distinct(text, [event, other])) == [False, False]


def test_paired_quote_and_risk_checks_are_independent(study):
    pytest.importorskip("number_parser")
    pytest.importorskip("pint")
    src = "Ira packed seven boxes."
    ans = "Ira packed 7 boxes."
    target = SimpleNamespace(
        owner="Ira",
        citations=(src,),
        answer_quote=ans,
        eligible=True,
        reference="7 boxes",
    )
    left = ["Ira", "seven boxes", "count", "box", "", "7"]
    right = ["Ira", "7 boxes", "count", "box", "", "7"]

    def check(point):
        return study.event_pairs.compare(
            "How many boxes?", src, ans, [target], [left], [point]
        )[0]

    assert check(right)["independent_quantity"]
    assert check(right[:2] + ["rate", "box", "day", "7"])["state"] == "different_role"
    assert check(right[:-1] + ["2"])["state"] == "different_value"
    assert not check(["Jan", *right[1:]]).get("anchored")
    target.eligible = False
    assert not check(right).get("independent_quantity")
    target.answer_quote = "7 boxes"
    assert not check(right).get("cited")


def test_base_must_be_traceable_to_question(study):
    case = ["Ted", "4 meters", "delta", "meter", "old reading", "4"]
    r = study.event_pairs.compare(
        "How far?",
        "Ted advanced 4 meters.",
        "Ted advanced 4 meters.",
        [object()],
        [case],
        [case],
    )
    assert r[0]["state"] == "unknown"
