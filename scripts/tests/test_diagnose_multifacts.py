"""Deterministic, parser-free regression coverage for both frozen syntax variants."""

from dataclasses import replace
import json
from pathlib import Path

import pytest


@pytest.fixture
def study(monkeypatch):
    root = Path(__file__).resolve().parents[2]
    for base in (
        "scripts",
        "apps/api/src",
        "services/grader/src",
        "packages/processor-policy/src",
    ):
        monkeypatch.syspath_prepend(str(root / base))
    import diagnose_multifacts

    return diagnose_multifacts


@pytest.mark.parametrize(
    "model,digest,correct",
    [
        (
            "sm",
            "2ceaced25faeec3fbddd61b8ad7d6674207566330715d450fa673ecf04f543ef",
            (89, 92),
        ),
        (
            "trf",
            "703a6e68256d8f5b14f8479764cb7d605dfc8445419f30bb8028e333408c1e9d",
            (91, 94),
        ),
    ],
)
def test_frozen_synthetic_extraction(study, tmp_path, model, digest, correct):
    for module in ("scipy.optimize", "pint", "number_parser", "networkx"):
        pytest.importorskip(module)
    root = Path(__file__).resolve().parents[2]
    receipt = json.loads(
        (root / "docs/examples/reading-multifacts-v1.json").read_bytes()
    )
    assert receipt["schema_version"] == "reading-multifacts-receipt-v1"
    assert receipt["contrasts_sha256"] == study.FIXTURE_SHA256
    assert receipt["baseline_manifest_sha256"] == study.BASELINE_MANIFEST_SHA256
    path = root / f"services/grader/tests/fixtures/reading_multifacts_{model}_v1.json"
    normalized = tmp_path / "fixture.json"
    normalized.write_bytes(path.read_bytes().replace(b"\r\n", b"\n"))
    syntax = study.load(normalized, study.inputs([]), digest)
    for enhanced, expected in enumerate(correct):
        results, trace = study.synthetic(syntax, bool(enhanced))
        arm = "enhanced" if enhanced else "basic"
        pinned = receipt["models"][model]["arms"][arm]
        assert results == {k: pinned[k] for k in ("annotated", "extracted")}
        assert results["annotated"]["correct"] == 96
        auto = results["extracted"]
        assert auto["correct"] == expected
        assert auto["false_support"] == auto["false_conflict"] == 0
        assert auto["correct_insufficient"] == 29
        assert len(trace) == 48
        assert all(
            not ob["via_enhanced"] or enhanced
            for row in trace
            for ob in row["observations"]
        )


def test_prior_guards_are_not_overridden_by_alignment(study):
    checks = dict.fromkeys(
        ("actor", "action", "object", "quantity", "relation"), "aligned"
    )
    sem = dict(
        status="supported",
        previous_risks=["ownership"],
        checks=checks,
        source_quotes=["He had seven bags."],
        answer_quote="Seven bags.",
    )
    point = dict(
        subject="He",
        evidence="seven bags",
        semantic=sem,
        risks=["ownership"],
        context=dict(source="He had seven bags.", anchor="seven bags"),
    )
    row = dict(official_points=[point], official_fit=["complete"])
    (target,) = study._targets(row)
    assert target.eligible
    for key in checks:
        checks[key] = "unknown"
        assert study._targets(row) == [replace(target, eligible=False)]
        checks[key] = "aligned"
    for field in ("context", "role", "negation", "source", "insufficient"):
        sem["previous_risks"] = [field]
        assert not study._targets(row)[0].eligible
    sem["previous_risks"] = []
    sem["source_quotes"] = ["Other statement."]
    assert not study._targets(row)[0].eligible


def test_metrics_do_not_inform_proposals(study, monkeypatch):
    from edu_grader.reading_multifact_review import Proposal
    from edu_grader.reading_multifacts import Verdict

    calls = []

    def review(*args, **kwargs):
        calls.append((args, kwargs))
        return [], [Proposal(Verdict("supported", "value"))]

    monkeypatch.setattr(study, "propose", review)
    raw = dict(question="Q", answer="A", official_points=[], official_fit=[])
    row = dict(
        index=1,
        kind="standard",
        before=[],
        expected=[0],
        blocked={"0": "not-visible"},
        complete=[0],
    )
    good, _ = study.development([(raw, row)], {}, False)
    bad, _ = study.development(
        [(raw, row | dict(expected=[], blocked={}, kind="swapped", complete=[]))],
        {},
        False,
    )
    assert calls[0] == calls[1]
    assert good["recovered_blocked"] == good["recovered_answers"] == 1
    assert (
        bad["regressed_answers"]
        == bad["new_false_support"]
        == bad["swapped_errors"]
        == 1
    )
    assert bad["new_without_complete_citations"] == 1


def test_failed_citation_does_not_hide_missing_answer_evidence(study, monkeypatch):
    from edu_grader.reading_multifact_review import Proposal
    from edu_grader.reading_multifacts import Verdict

    results = iter(
        [
            ([], None),
            ([Verdict("supported", "dummy")], None),
            ([Verdict("supported", "dummy")], 0),
        ]
    )

    def review(*args, **kwargs):
        observations, partner = next(results)
        return observations, [
            Proposal(Verdict("insufficient", "citation_path", partner))
        ]

    monkeypatch.setattr(study, "propose", review)
    raw = dict(question="Q", answer="A", official_points=[], official_fit=[])
    pairs = [
        (
            raw,
            dict(
                index=i,
                kind="standard",
                before=[],
                expected=[0],
                blocked={"0": "held"},
                complete=[0],
            ),
        )
        for i in range(3)
    ]
    stats, _ = study.development(pairs, {}, False)
    assert stats["remaining_reasons"] == {"citation_path": 3}
    assert stats["remaining_by_assignment"]["citation_path"] == {
        "no_observations": 1,
        "unassigned": 1,
        "assigned": 1,
    }
    assert stats["recovered_blocked"] == 0


def test_output_is_exclusive(study, tmp_path):
    with pytest.raises(FileExistsError):
        study.study(None, None, None, None, tmp_path)
    assert not list(tmp_path.iterdir())
