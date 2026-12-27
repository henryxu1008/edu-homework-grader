"""Synthetic regressions for the offline diagnostic, independent of the v8 files."""

from collections import Counter, defaultdict
import hashlib
import json
import os
from pathlib import Path
from types import SimpleNamespace
import zipfile

import pytest


@pytest.fixture
def audit(monkeypatch):
    root = Path(__file__).resolve().parents[2]
    for relative in (
        "apps/api/src",
        "services/grader/src",
        "packages/processor-policy/src",
        "scripts",
    ):
        monkeypatch.syspath_prepend(str(root / relative))
    import diagnose_reading_roles

    return diagnose_reading_roles


@pytest.fixture
def case(audit):
    from edu_grader.contextual_reading import JointEvidence
    from edu_grader.reading_assistance import AssistanceRequest
    from edu_grader.semantic_review import reconcile

    request = AssistanceRequest(
        schema_version="reading-evidence-v2",
        prompt="What did Flo find?",
        reading_material="Flo found a book.",
        text="A book.",
        rule={
            "scoring_points": [
                dict(
                    id="p1",
                    score=1,
                    subject="",
                    evidence_phrases=["a book"],
                    alternatives=["one book"],
                )
            ]
        },
    )
    baseline = JointEvidence(
        points=[
            dict(
                code="p1",
                reason="phrase",
                risks=[],
                context=dict(
                    focus="detail",
                    source=dict(start=0, end=17),
                    anchor=dict(start=10, end=16),
                ),
            )
        ]
    )
    content = audit.content_for(request, baseline)
    findings = audit.Findings(
        points=[
            dict(
                point=1,
                source_ids=[1],
                checks=dict.fromkeys(
                    ["actor", "action", "object", "relation", "quantity"], "aligned"
                ),
            )
        ]
    )
    entry = dict(
        model=audit.MODEL,
        key=audit.prediction_key(audit.MODEL, content),
        state="ok",
        findings=findings.model_dump(),
        evidence=reconcile(request, baseline, findings).model_dump(),
    )
    return entry, request, baseline, content, audit.MODEL, None


def test_bad_digest_rejected_before_unzipping(audit, tmp_path):
    invalid = tmp_path / "invalid.zip"
    invalid.write_bytes(b"invalid")
    with pytest.raises(ValueError, match="receipt"):
        audit.diagnose(invalid)


def test_unrecognized_code_never_runs(audit, tmp_path, monkeypatch):
    source = tmp_path / "code-v8.zip"
    source.write_bytes(b"wrong code")
    monkeypatch.setattr(audit.subprocess, "run", lambda *a, **kw: pytest.fail("ran"))
    with pytest.raises(ValueError, match="Code does not match"):
        audit.verify_frozen(
            tmp_path / "input.zip", source, json.loads(audit.RECEIPT.read_bytes())
        )


def test_failed_frozen_replay_stops_before_development_review(
    audit, tmp_path, monkeypatch
):
    archive = tmp_path / "input.zip"
    archive.write_bytes(b"unopened")
    receipt = tmp_path / "receipt.json"
    receipt.write_text(
        json.dumps(
            {
                "versions": {
                    "v8": {
                        "archive_sha256": hashlib.sha256(
                            archive.read_bytes()
                        ).hexdigest()
                    }
                }
            }
        )
    )
    monkeypatch.setattr(audit, "RECEIPT", receipt)

    def reject(*args):
        raise ValueError("Frozen verdict changed")

    monkeypatch.setattr(audit, "verify_frozen", reject)
    with pytest.raises(ValueError, match="Frozen verdict changed"):
        audit.diagnose(archive, tmp_path / "code.zip")


@pytest.mark.parametrize("wrong", [None, "version", "git_sha", "answers"])
def test_frozen_verifier_uses_pinned_code_and_checks_manifest(
    audit, tmp_path, monkeypatch, wrong
):
    source, archive = tmp_path / "code-v8.zip", tmp_path / "input.zip"
    with zipfile.ZipFile(source, "w") as bundle:
        bundle.writestr("code-v8/scripts/archive_reading_review.py", b"")
    version = dict(
        source_sha256=hashlib.sha256(source.read_bytes()).hexdigest(),
        archive_sha256="a" * 64,
        git_sha="b" * 40,
    )
    receipt = dict(answers=7, versions={"v8": version})
    roots = []

    def run(args, *, cwd, env, check, stdout):
        assert check is True and (cwd / args[2]).is_file()
        assert args[3:] == [
            "verify",
            str(archive.resolve()),
            "--sha256",
            version["archive_sha256"],
        ]
        assert all(
            Path(p).is_relative_to(cwd) for p in env["PYTHONPATH"].split(os.pathsep)
        )
        roots.append(cwd)
        manifest = dict(version="v8", git_sha=version["git_sha"], answers=7)
        if wrong:
            manifest[wrong] = "wrong"
        return SimpleNamespace(stdout=json.dumps(manifest))

    monkeypatch.setattr(audit.subprocess, "run", run)
    if wrong:
        with pytest.raises(ValueError, match="metadata"):
            audit.verify_frozen(archive, source, receipt)
    else:
        audit.verify_frozen(archive, source, receipt)
    assert not roots[0].exists()


def test_request_or_malformed_verdict_aborts_before_experiment(
    audit, case, monkeypatch
):
    monkeypatch.setattr(audit, "review_roles", lambda *a: pytest.fail("experiment ran"))
    entry = case[0]
    with pytest.raises(ValueError, match="identity"):
        audit.replay(entry | {"key": "changed"}, *case[1:])
    with pytest.raises(ValueError, match="points"):
        audit.replay(entry | {"evidence": {}}, *case[1:])


@pytest.mark.parametrize("tamper", ["source", "checks", "reason", None])
def test_replay_validates_checks_sources_and_core(audit, case, monkeypatch, tamper):
    from edu_grader.semantic_review import reconcile

    def experiment(*args):
        revised = reconcile(*args)
        point = revised.points[0]
        if tamper == "source":
            point.semantic.source_quotes = []
        if tamper == "checks":
            point.semantic.checks.quantity = "conflict"
        if tamper == "reason":
            point.reason = "needs_check"
            point.risks = []
        return revised, ["unchanged/no_quantity"]

    monkeypatch.setattr(audit, "review_roles", experiment)
    if tamper:
        with pytest.raises(ValueError):
            audit.replay(*case)
    else:
        result, reasons = audit.replay(*case)
        assert reasons == ["unchanged/no_quantity"]
        assert result.points[0].semantic.source_quotes == [case[1].reading_material]


def test_timeout_stays_in_denominator_without_any_role_review(audit, case, monkeypatch):
    monkeypatch.setattr(
        audit, "review_roles", lambda *a: pytest.fail("fallback reviewed")
    )
    revised, reasons = audit.replay(case[0] | {"state": "timeout"}, *case[1:])
    report = defaultdict(Counter)
    row = dict(
        id="A01", kind="foil", expected=[], local_hybrid=[0], local_state="timeout"
    )
    audit.record(report, row, "local", case[2], revised, reasons)
    assert report["states"] == {"timeout": 1}
    assert report["all"]["answers"] == report["all"]["after_zero_errors"] == 1
    assert report["all"]["regressed"] == report["all"]["recovered"] == 0
    assert not report["point_states"]


def test_answer_and_point_changes_are_counted_separately(audit):
    report = defaultdict(Counter)
    row = dict(
        id="B01",
        kind="partial",
        expected=[1],
        official=[0, 1],
        official_hybrid=[0],
        official_state="ok",
        official_points=[{"risks": []}, {"risks": ["quantity", "ownership"]}],
    )
    revised = SimpleNamespace(
        points=[SimpleNamespace(risks=["quantity"]), SimpleNamespace(risks=[])]
    )
    reasons = ["conflict/unit", "verified/owner"]
    audit.record(report, row, "official", None, revised, reasons)
    assert report["group/B"]["recovered"] == report["kind/partial"]["recovered"] == 1
    assert report["corrected_points"] == {"conflict/unit": 1, "verified/owner": 1}
    assert report["previously_blocked_points"] == {"verified/owner": 1}
    assert report["changed_by_risk/quantity"]["answers"] == 1
    assert report["changed_by_risk/ownership"]["answers"] == 1
    assert audit.compare([1], [1], [0])["regressed"] == 1


def test_offsetting_zero_errors_are_visible(audit):
    totals = Counter(audit.compare([], [], [0]))
    totals.update(audit.compare([], [1], []))
    assert totals["before_zero_errors"] == totals["after_zero_errors"] == 1
    assert totals["new_zero_errors"] == totals["fixed_zero_errors"] == 1
