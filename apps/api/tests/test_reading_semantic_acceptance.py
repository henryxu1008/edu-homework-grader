"""Acceptance isolation and metrics. No PowerShell, external API or model required."""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from edu_grader_processor_policy import ProcessorPolicyError


@pytest.fixture
def runner(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).parents[3] / "scripts"))
    import verify_reading_semantics as acceptance

    return acceptance


def test_unregistered_inputs_are_rejected_before_loading_any_baseline(runner, tmp_path):
    fixture = tmp_path / "unregistered.json"
    fixture.write_text("[]", encoding="utf8")
    with pytest.raises(ValueError, match="Unregistered"):
        runner.read_cases(fixture, tmp_path / "absent.json")


def test_reading_acceptance_is_isolated_from_generation_and_blocks_identifiers(runner):
    body = runner.payload("synthetic")
    assert body["model"] == "gpt-5.4-mini-2026-03-17"
    assert body["store"] is False and "tools" not in body
    assert body["text"]["format"]["name"] == "reading_review"
    assert body["text"]["format"]["strict"] is True
    assert "previous_response_id" not in body
    with pytest.raises(ProcessorPolicyError):
        runner.payload("Student ID: 984201")


@pytest.mark.parametrize(
    ("status", "data", "expected"),
    [
        (429, {}, "http_429"),
        (200, {"status": "incomplete"}, "incomplete_or_different_model"),
        (200, {"status": "completed", "model": "other"}, "incomplete_or_different_model"),
        (
            200,
            {
                "status": "completed",
                "model": "gpt-5.4-mini-2026-03-17",
                "output": [{"type": "message", "content": [{"type": "refusal"}]}],
            },
            "no_structured_output",
        ),
    ],
)
def test_provider_failures_do_not_become_evidence(runner, monkeypatch, status, data, expected):
    def transport(args, **kwargs):
        assert args[-1] == "-ReadingReview"
        assert json.loads(kwargs["input"])["input"] == "synthetic"
        return SimpleNamespace(returncode=0, stdout=f"{status}\n{json.dumps(data)}".encode())

    monkeypatch.setattr(runner.subprocess, "run", transport)
    with pytest.raises(RuntimeError, match=expected):
        runner.official("synthetic")


def test_wrong_partial_point_and_missing_decisions_both_count_as_failures(runner):
    from summarize_reading_semantics import expected_points, metrics

    partial = expected_points({"score": 0.5, "supported_index": 1}, 2)
    assert partial == [1]
    rows = [
        dict(kind="partial", baseline=[1], expected=partial, candidate=[0]),
        dict(kind="relation", baseline=[], expected=[], candidate=None),
        dict(kind="relation", baseline=[], expected=[], candidate=[1]),
    ]
    scores = metrics(rows, "candidate")
    assert scores["exact"] == scores["partial"] == 0
    assert scores["no_decision"] == scores["missed_zero"] == scores["missed_relation"] == 1
    assert scores["regressions"] == 3
