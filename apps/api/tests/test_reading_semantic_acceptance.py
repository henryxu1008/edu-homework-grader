"""Acceptance isolation and metrics. No PowerShell, external API or model required."""

import hashlib
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from edu_grader_processor_policy import ProcessorPolicyError

SYNTHETIC = json.dumps({"points": [{"point": 1}], "passage": [{"line": 1}]})


@pytest.fixture
def runner(monkeypatch):
    root = Path(__file__).parents[3]
    monkeypatch.syspath_prepend(str(root / "services/grader/src"))
    monkeypatch.syspath_prepend(str(root / "scripts"))
    import verify_reading_semantics as acceptance

    return acceptance


def test_unregistered_inputs_are_rejected_before_loading_any_baseline(runner, tmp_path):
    fixture = tmp_path / "unregistered.json"
    fixture.write_text("[]", encoding="utf8")
    with pytest.raises(ValueError, match="Unregistered"):
        runner.read_cases(fixture, tmp_path / "absent.json")


def test_accepted_fixture_cannot_use_another_registered_baseline(runner, monkeypatch, tmp_path):
    assert runner.SEALED in runner.REGISTERED
    assert "a1dafdb3c17ea76d35ffb444df2fe1a3ac3d539bcf4749c347dd32d99a81e55f" in runner.REGISTERED
    fixture, baseline = tmp_path / "sample", tmp_path / "record"
    fixture.write_bytes(b"[]")
    digest = hashlib.sha256(b"[]").hexdigest()
    monkeypatch.setattr(runner, "REGISTERED", runner.REGISTERED | {digest})
    baseline.write_text(json.dumps({"input_sha256": runner.SEALED}), encoding="utf8")
    with pytest.raises(ValueError, match="Wrong baseline"):
        runner.read_cases(fixture, baseline)
    baseline.write_text(json.dumps({"input_sha256": digest}), encoding="utf8")
    assert runner.read_inputs(fixture, baseline)[:2] == (digest, [])


@pytest.mark.parametrize("digest", ["", "A" * 64, "f" * 63, "f" * 65, "g" * 64, "f" * 64 + "\n"])
def test_local_digest_requires_exact_lowercase_hex(runner, digest):
    with pytest.raises(ValueError):
        runner.model_digest(digest)


def test_local_identity_binds_key_without_changing_wire_alias_or_legacy_key(runner):
    model = "reading-review"
    old = hashlib.sha256(json.dumps([model, runner.payload(SYNTHETIC)], sort_keys=True).encode())
    legacy = runner.prediction_key(model, SYNTHETIC)
    assert legacy == old.hexdigest()
    a = runner.prediction_key(model, SYNTHETIC, "a" * 64)
    b = runner.prediction_key(model, SYNTHETIC, "b" * 64)
    assert len({a, b, legacy}) == 3
    with pytest.raises(ValueError, match="Only local"):
        runner.prediction_key(runner.MODEL, SYNTHETIC, "a" * 64)


@pytest.mark.parametrize(
    "options",
    [
        ["--local-port", "9090", "--workers", "0"],
        ["--local-port", "9090", "--workers", "4"],
        ["--official", "--workers", "1"],
        ["--official", "--local-sha256", "a" * 64],
    ],
)
def test_invalid_run_options_stop_before_input(runner, monkeypatch, options):
    monkeypatch.setattr(sys, "argv", ["verify", "input", "record", "output", *options])
    with pytest.raises(SystemExit) as exc:
        runner.main()
    assert exc.value.code == 2


@pytest.mark.parametrize(
    ("options", "expected_workers"),
    [([], 1), (["--workers", "2"], 2), (["--workers", "3"], 3), (["--official"], 3)],
)
def test_worker_counts_and_timeout_state(runner, monkeypatch, tmp_path, options, expected_workers):
    model_args = (
        [] if "--official" in options else ["--local-port", "9090", "--local-sha256", "a" * 64]
    )
    monkeypatch.setattr(
        sys, "argv", ["verify", "input", "record", str(tmp_path), *model_args, *options]
    )
    monkeypatch.setattr(runner, "read_cases", lambda *_: [(None, None)])
    monkeypatch.setattr(runner, "content_for", lambda *_: SYNTHETIC)
    pool = runner.ThreadPoolExecutor

    def executor(max_workers):
        assert max_workers == expected_workers
        return pool(max_workers=max_workers)

    def timeout(*args):
        raise runner.httpx.ReadTimeout("timeout")

    monkeypatch.setattr(runner, "ThreadPoolExecutor", executor)
    monkeypatch.setattr(runner, "official", timeout)
    monkeypatch.setattr(runner.LocalReviewer, "review", timeout)
    runner.main()
    result = json.loads((tmp_path / "000.json").read_bytes())
    assert result["state"] == "timeout"
    if model_args:
        assert result["model"] == "reading-review" and result["local_sha256"] == "a" * 64
    else:
        assert result["model"] == runner.MODEL and "local_sha256" not in result


def test_invalid_citation_is_distinct_from_network_failure(runner, monkeypatch, tmp_path):
    monkeypatch.setattr(
        sys, "argv", ["verify", "input", "record", str(tmp_path), "--local-port", "9090"]
    )
    monkeypatch.setattr(runner, "read_cases", lambda *_: [(None, None)])
    monkeypatch.setattr(runner, "content_for", lambda *_: SYNTHETIC)
    monkeypatch.setattr(runner.LocalReviewer, "review", lambda *_: SimpleNamespace(model_dump=dict))

    def invalid(*args):
        raise ValueError("Invalid evidence attribution")

    def disconnected(*args):
        raise runner.httpx.ConnectError("offline")

    monkeypatch.setattr(runner, "reconcile", invalid)
    runner.main()
    path = tmp_path / "000.json"
    assert json.loads(path.read_bytes())["state"] == "invalid_citation"
    path.unlink()
    monkeypatch.setattr(runner.LocalReviewer, "review", disconnected)
    with pytest.raises(SystemExit, match="provider error"):
        runner.main()
    assert not path.exists()


def test_summary_rejects_mixed_local_models_even_when_each_key_matches_its_label(
    runner, monkeypatch, tmp_path
):
    import summarize_reading_semantics as summary

    items = [{"id": "test", "responses": [{"kind": "echo", "score": 0}] * 2}]
    record = {"rows": [{"seconds": 1}] * 2}
    req = SimpleNamespace(prompt="Question", text="Response", reading_material="Passage")
    old = SimpleNamespace(points=[SimpleNamespace(risks=["context"])])
    monkeypatch.setattr(summary, "read_inputs", lambda *_: ("c" * 64, items, record))
    monkeypatch.setattr(summary, "build_cases", lambda *_: [(req, old)] * 2)
    monkeypatch.setattr(summary, "checked", lambda *_: None)
    monkeypatch.setattr(summary, "content_for", lambda *_: SYNTHETIC)
    local, official = tmp_path / "local", tmp_path / "official"
    for folder, model, digest in (
        (local, runner.LOCAL_MODEL, "a" * 64),
        (official, runner.MODEL, None),
    ):
        folder.mkdir()
        for i in range(2):
            entry = {
                "model": model,
                "key": runner.prediction_key(model, SYNTHETIC, digest),
                "state": "timeout",
                "seconds": 2,
            }
            if digest:
                entry["local_sha256"] = digest
            (folder / f"{i:03d}.json").write_text(json.dumps(entry), encoding="utf8")
    result = summary.summarize(None, None, local, official, "a" * 64)
    assert result["input_sha256"] == "c" * 64 and result["local_sha256"] == "a" * 64
    with pytest.raises(ValueError, match="prediction identity"):
        summary.summarize(None, None, local, official)
    path = local / "001.json"
    bad = json.loads(path.read_bytes())
    bad["local_sha256"] = "b" * 64
    for key in (bad["key"], runner.prediction_key(runner.LOCAL_MODEL, SYNTHETIC, "b" * 64)):
        bad["key"] = key
        path.write_text(json.dumps(bad), encoding="utf8")
        with pytest.raises(ValueError, match="prediction identity"):
            summary.summarize(None, None, local, official, "a" * 64)


def test_reading_acceptance_is_isolated_from_generation_and_blocks_identifiers(runner):
    body = runner.payload(SYNTHETIC)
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
        assert json.loads(kwargs["input"])["input"] == SYNTHETIC
        return SimpleNamespace(returncode=0, stdout=f"{status}\n{json.dumps(data)}".encode())

    monkeypatch.setattr(runner.subprocess, "run", transport)
    with pytest.raises(RuntimeError, match=expected):
        runner.official(SYNTHETIC)


def test_wrong_partial_point_and_missing_decisions_both_count_as_failures(runner):
    from summarize_reading_semantics import expected_points, metrics

    partial = expected_points({"score": 0.5, "supported_index": 1}, 2)
    assert partial == [1]
    rows = [
        {"kind": "partial", "baseline": [1], "expected": partial, "candidate": [0]},
        {"kind": "relation", "baseline": [], "expected": [], "candidate": None},
        {"kind": "relation", "baseline": [], "expected": [], "candidate": [1]},
    ]
    scores = metrics(rows, "candidate")
    assert scores["exact"] == scores["partial"] == 0
    assert scores["no_decision"] == scores["missed_zero"] == scores["missed_relation"] == 1
    assert scores["regressions"] == 3
