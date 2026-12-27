"""Acceptance isolation and metrics. No PowerShell, external API or model required."""

import hashlib
import json
import sys
from pathlib import Path
from threading import Event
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


def toy_items(singles, pairs):
    # Independent toy passages, never the registered fixture.
    items = []
    for group in "ABC":
        for i in range(1, singles + pairs + 1):
            paired = i > singles
            facts = [
                {"subject": "Lee" if paired else "", "answer": "red", "alternatives": ["ruby"]}
            ]
            if paired:
                facts.append({"subject": "Kim", "answer": "blue", "alternatives": ["navy"]})
            responses = [
                {"kind": kind, "text": "Example", "score": int(kind in ("standard", "paraphrase"))}
                for kind in (
                    "standard",
                    "paraphrase",
                    "relation",
                    "negation",
                    "foil",
                    "echo",
                    "unrelated",
                )
            ]
            if paired:
                responses.extend(
                    [
                        {"kind": "swapped", "text": "Switched", "score": 0},
                        {
                            "kind": "partial",
                            "text": "Incomplete",
                            "score": 0.5,
                            "supported_index": i % 2,
                        },
                    ]
                )
            items.append(
                {
                    "id": f"{group}{i:02d}",
                    "material": "Lee chose red. Kim chose blue.",
                    "prompt": "Which colour?",
                    "facts": facts,
                    "responses": responses,
                }
            )
    return items


@pytest.fixture
def large_items():
    return toy_items(12, 8)


@pytest.fixture
def annotated_items():
    items = toy_items(26, 18)
    for item in items:
        item["material"] += "\nArt began. They painted."
        item["facts"][0]["lines"] = [1, 3]
        if len(item["facts"]) == 2:
            item["facts"][1]["lines"] = [2]
    return items


def unlocated_rows(items):
    rows = []
    for item in items:
        points = [
            {
                "code": f"p{i}",
                "context": {"focus": "detail"},
                "risks": ["source"],
                "reason": "needs_check",
            }
            for i in range(1, len(item["facts"]) + 1)
        ]
        rows.extend({"evidence": {"points": points}, "seconds": 1} for _ in item["responses"])
    return rows


def test_large_run_counts_unavailable_sources_in_every_group(
    runner, large_items, tmp_path, monkeypatch
):
    import summarize_reading_semantics as summary

    assert runner.LARGE_SEALED == "8f8cc361ce3b903b4056c71c360a714bf842335e41843e234ade955147556afb"
    assert runner.LARGE_SEALED in runner.REGISTERED
    data = json.dumps(large_items).encode()
    digest = hashlib.sha256(data).hexdigest()
    monkeypatch.setattr(runner, "REGISTERED", {digest})
    monkeypatch.setattr(runner, "LARGE_SEALED", digest)
    monkeypatch.setattr(summary, "LARGE_SEALED", digest)
    fixture, baseline = tmp_path / "items", tmp_path / "baseline"
    fixture.write_bytes(data)
    rows = unlocated_rows(large_items)
    baseline.write_text(json.dumps({"input_sha256": digest, "rows": rows}), encoding="utf8")
    result = summary.summarize(fixture, baseline, tmp_path, tmp_path)
    assert result["answers"] == len(result["rows"]) == 468
    assert "citations" not in result and "required_lines" not in result["rows"][0]
    assert result["questions"] == 60 and result["zero"] == 324
    assert result["timing"]["official"] == {"median": None, "p95": None}
    assert set(result["groups"]) == set("ABC")
    for group in result["groups"].values():
        assert group["answers"] == 156 and group["questions"] == 20
        assert group["kinds"]["partial"] == group["kinds"]["swapped"] == 8
        assert group["fallbacks"] == {"local": 156, "official": 156}
        assert group["states"]["local"] == {"unavailable_reference": 156}
        assert group["metrics"]["official"]["no_decision"] == 156
        assert group["metrics"]["official_hybrid"]["exact"] == group["zero"] == 108
    baseline.write_text(json.dumps({"input_sha256": digest, "rows": rows[:-1]}), encoding="utf8")
    with pytest.raises(ValueError, match="fixture size"):
        runner.read_cases(fixture, baseline)


@pytest.mark.parametrize(
    "error", ["id", "anchor", "composition", "count", "kind", "score", "index", "bool"]
)
def test_large_design_rejects_mislabeling_and_ambiguous_anchors(runner, large_items, error):
    first, last = large_items[0], large_items[-1]
    if error == "id":
        first["id"] = last["id"]
    elif error == "anchor":
        first["material"] += " Another red item."
    elif error == "composition":
        first["id"], last["id"] = last["id"], first["id"]
    elif error == "count":
        first["responses"].pop()
    elif error == "kind":
        first["responses"][0]["kind"] = "paraphrase"
    elif error == "score":
        first["responses"][0]["score"] = 0
    elif error == "index":
        last["responses"][-1]["supported_index"] = 2
    elif error == "bool":
        last["responses"][-1]["supported_index"] = True
    with pytest.raises(ValueError):
        runner.validate_large_fixture(large_items)


@pytest.mark.parametrize(
    "lines", [None, 1, [], [True], [1.0], [0, 1], [1, 5], [2, 3], [1, 1], [3, 1], [1, 2, 3, 4]]
)
def test_annotated_fixture_requires_ordered_unique_lines_with_anchor(
    runner, annotated_items, lines
):
    annotated_items[0]["facts"][0]["lines"] = lines
    with pytest.raises(ValueError, match="required lines"):
        runner.validate_large_fixture(annotated_items, annotated=True)


def test_annotated_design_checks_ids_and_partial_balance_per_group(runner, annotated_items):
    first, paired = annotated_items[0], annotated_items[26]
    first["id"], paired["id"] = paired["id"], first["id"]
    with pytest.raises(ValueError, match="composition"):
        runner.validate_large_fixture(annotated_items, annotated=True)
    first["id"], paired["id"] = paired["id"], first["id"]
    paired["responses"][-1]["supported_index"] = 0
    annotated_items[-1]["responses"][-1]["supported_index"] = 1
    with pytest.raises(ValueError, match="Unbalanced"):
        runner.validate_large_fixture(annotated_items, annotated=True)


def test_annotated_replay_keeps_gold_out_of_input_and_counts_fallbacks(
    runner, annotated_items, tmp_path, monkeypatch
):
    import summarize_reading_semantics as summary

    assert (
        runner.CITATION_SEALED == "b9e39a79231c77685ec36fdeba273d1c8a733ef195e04e8edcb26b5f1f0a86db"
    )
    assert runner.CITATION_SEALED in runner.REGISTERED
    annotated_items[0]["prompt"] = "Which colour did Lee choose when art began?"
    data = json.dumps(annotated_items).encode()
    digest = hashlib.sha256(data).hexdigest()
    monkeypatch.setattr(runner, "REGISTERED", {digest})
    monkeypatch.setattr(runner, "CITATION_SEALED", digest)
    monkeypatch.setattr(summary, "CITATION_SEALED", digest)
    fixture, baseline = tmp_path / "items", tmp_path / "baseline"
    fixture.write_bytes(data)
    rows = unlocated_rows(annotated_items)
    rows[0]["evidence"]["points"] = [
        {
            "code": "p1",
            "context": {
                "focus": "detail",
                "source": {"start": 0, "end": 14},
                "anchor": {"start": 10, "end": 13},
            },
            "risks": [],
            "reason": "phrase",
        }
    ]
    baseline.write_text(json.dumps({"input_sha256": digest, "rows": rows}), encoding="utf8")
    with pytest.raises(ValueError, match="local-sha256"):
        runner.read_cases(fixture, baseline, runner.LOCAL_MODEL)
    req, old = runner.read_cases(fixture, baseline)[0]
    content = runner.content_for(req, old)
    wire = json.loads(content)
    assert set(wire) == {"question", "passage", "points", "answer"}
    # Inferred citation hints may vary by runtime. Changing only fixture
    # annotations and answer labels must never change a single input byte.
    annotated_items[0]["facts"][0]["lines"] = [1, 2, 4]
    annotated_items[0]["responses"][0].update(kind="negation", score=0)
    alternate = runner.build_cases(annotated_items, {"input_sha256": digest, "rows": rows})
    assert runner.content_for(*alternate[0]) == content
    checks = dict.fromkeys(("actor", "action", "object", "relation", "quantity"), "aligned")
    findings = summary.Findings.model_validate(
        {
            "points": [
                {"point": 1, "source_ids": [1, 3, 2], "checks": checks, "answer_fit": "complete"}
            ]
        }
    )
    local, official = tmp_path / "local", tmp_path / "official"
    for folder, model, sha in (
        (local, runner.LOCAL_MODEL, "a" * 64),
        (official, runner.MODEL, None),
    ):
        folder.mkdir()
        entry = {
            "model": model,
            "local_sha256": sha,
            "key": runner.prediction_key(model, content, sha),
            "state": "invalid_citation" if sha else "ok",
            "findings": findings.model_dump(),
            "evidence": runner.reconcile(req, old, findings).model_dump(),
            "seconds": 1,
        }
        (folder / "000.json").write_text(json.dumps(entry), encoding="utf8")
    with pytest.raises(ValueError, match="local-sha256"):
        summary.summarize(fixture, baseline, local, official)
    result = summary.summarize(fixture, baseline, local, official, "a" * 64)
    assert (result["questions"], result["answers"], result["zero"]) == (132, 1032, 714)
    assert result["kinds"]["partial"] == 54
    row = result["rows"][0]
    assert row["required_lines"] == [[1, 3]]
    assert row["official_lines"] == [[1, 2, 3]] and row["local_lines"] == [[]]
    assert result["rows"][-1]["local_lines"] == [[], []]
    assert result["groups"]["A"]["citations"]["official"]["combined"]["total"] == 88
    metrics = result["citations"]["official"]
    assert metrics["standard"] == {
        "total": 132,
        "complete": 1,
        "exact": 0,
        "accepted": 1,
        "accepted_complete": 1,
        "accepted_without_full": 0,
        "missing": 131,
        "required": 264,
        "correct": 2,
        "cited": 3,
        "precision": 2 / 3,
    }
    assert metrics["paraphrase"]["missing"] == 132
    assert metrics["combined"]["total"] == 264
    fallback = result["citations"]["local"]["standard"]
    assert fallback["missing"] == 132 and fallback["accepted_without_full"] == 1
    assert fallback["complete"] == 0 and fallback["precision"] is None

    # Even a matching cache key and internally consistent evidence cannot
    # substitute the anchor alone for a required context line.
    assert "1" not in wire["points"][0]["citation_options"]
    findings.points[0].source_ids = [1]
    path = official / "000.json"
    altered = json.loads(path.read_bytes())
    altered["findings"] = findings.model_dump()
    with pytest.raises(ValueError, match="Invalid evidence attribution"):
        runner.reconcile(req, old, findings)
    altered["evidence"]["points"][0]["semantic"]["source_quotes"] = altered["evidence"]["points"][
        0
    ]["semantic"]["source_quotes"][:1]
    path.write_text(json.dumps(altered), encoding="utf8")
    with pytest.raises(ValueError, match="Invalid evidence attribution"):
        summary.summarize(fixture, baseline, local, official, "a" * 64)


def test_citations_cannot_borrow_another_points_lines_or_acceptance(runner):
    from summarize_reading_semantics import citation_metrics

    row = {
        "kind": "paraphrase",
        "required_lines": [[1, 2, 3], [2, 4]],
        "official_lines": [[1, 3], [2, 4]],
        "official_hybrid": [0],
    }
    result = citation_metrics([row], "official", "paraphrase")
    assert result["total"] == 2 and result["exact"] == result["complete"] == 1
    assert result["accepted_complete"] == 0 and result["accepted_without_full"] == 1
    assert result["required"] == 5 and result["correct"] == result["cited"] == 4


@pytest.mark.parametrize("digest", ["", "A" * 64, "f" * 63, "f" * 65, "g" * 64, "f" * 64 + "\n"])
def test_local_digest_requires_exact_lowercase_hex(runner, digest):
    with pytest.raises(ValueError):
        runner.model_digest(digest)


def test_pinned_local_cache_tracks_the_actual_inference_protocol(runner, monkeypatch):
    sha = "a" * 64
    local = runner.prediction_key(runner.LOCAL_MODEL, SYNTHETIC, sha)
    official = runner.prediction_key(runner.MODEL, SYNTHETIC)
    original = runner.local_payload
    monkeypatch.setattr(runner, "local_payload", lambda s: original(s) | {"max_tokens": 10})
    assert local != runner.prediction_key(runner.LOCAL_MODEL, SYNTHETIC, sha)
    assert official == runner.prediction_key(runner.MODEL, SYNTHETIC)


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
        ["--official", "--workers", "2"],
        ["--official", "--workers", "6"],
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
    [
        ([], 1),
        (["--workers", "2"], 2),
        (["--workers", "3"], 3),
        (["--official"], 3),
        (["--official", "--workers", "4"], 4),
        (["--official", "--workers", "5"], 5),
    ],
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


def test_slow_first_request_does_not_block_the_next_slot(runner):
    fourth = Event()

    def run(i):
        if i == 0:
            assert fourth.wait(3)
        if i == 3:
            fourth.set()
        return "ok"

    runner.run_cases(run, 4, 3, is_official=True)


@pytest.mark.parametrize(
    "error", ["http_400", "http_401", "http_403", "http_404", "http_429", "private detail"]
)
def test_official_stops_without_caching_or_printing_untrusted_errors(
    runner, monkeypatch, tmp_path, capsys, error
):
    attempts = []

    def fail(content):
        attempts.append(content)
        raise RuntimeError(error)

    monkeypatch.setattr(sys, "argv", ["verify", "input", "record", str(tmp_path), "--official"])
    monkeypatch.setattr(runner, "read_cases", lambda *_: [(None, None)] * 12)
    monkeypatch.setattr(runner, "content_for", lambda *_: SYNTHETIC)
    monkeypatch.setattr(runner, "official", fail)
    with pytest.raises(SystemExit, match="provider error"):
        runner.main()
    assert 1 <= len(attempts) <= 3
    assert not list(tmp_path.iterdir())
    assert "private detail" not in capsys.readouterr().out


def test_official_still_stops_on_three_failures_with_five_slots(runner):
    with pytest.raises(SystemExit, match="Three consecutive"):
        runner.run_cases(lambda _: "timeout", 12, 5, is_official=True)


def test_resume_counts_only_new_provider_attempts(runner, monkeypatch, tmp_path):
    calls = []

    def content_for(index, old):
        if index < 7:
            raise ValueError("Unavailable source")
        return SYNTHETIC

    def timeout(content):
        calls.append(content)
        raise TimeoutError

    monkeypatch.setattr(sys, "argv", ["verify", "input", "record", str(tmp_path), "--official"])
    monkeypatch.setattr(runner, "read_cases", lambda *_: [(i, None) for i in range(11)])
    monkeypatch.setattr(runner, "content_for", content_for)
    monkeypatch.setattr(runner, "official", timeout)
    for i in range(7, 10):
        entry = {
            "model": runner.MODEL,
            "key": runner.prediction_key(runner.MODEL, SYNTHETIC),
            "state": "timeout",
            "seconds": 1,
        }
        (tmp_path / f"{i:03d}.json").write_text(json.dumps(entry), encoding="utf8")
    runner.main()
    assert calls == [SYNTHETIC]
    assert json.loads((tmp_path / "010.json").read_bytes())["state"] == "timeout"
    assert len(list(tmp_path.iterdir())) == 4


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


def test_followup_study_requires_unique_inputs_and_registered_annotations(runner):
    items = toy_items(52, 36)
    for t in items:
        t["material"] += f" Study {t['id']}."
        t["prompt"] += f" Item {t['id']}."
        for i, f in enumerate(t["facts"]):
            f["lines"] = [i + 1, 3]
        for a in t["responses"]:
            a["text"] = f"{t['id']} {a['kind']}"
    assert runner.FOLLOWUP_SEALED in runner.REGISTERED
    assert runner.STRUCTURED_SEALED in runner.REGISTERED
    assert runner.STRUCTURED_SEALED != runner.FOLLOWUP_SEALED
    assert set(runner.EXPANDED_SEALED) == {runner.FOLLOWUP_SEALED, runner.STRUCTURED_SEALED}
    assert runner.model_digest(runner.FOLLOWUP_SEALED)
    runner.validate_large_fixture(items, annotated=True, expanded=True)
    assert sum(len(item["responses"]) for item in items) == 2064
    with pytest.raises(ValueError, match="annotations"):
        runner.validate_large_fixture(items, expanded=True)
    items[-1]["responses"][0]["text"] = items[0]["responses"][0]["text"].lower() + "!"
    with pytest.raises(ValueError, match="repeated"):
        runner.validate_large_fixture(items, annotated=True, expanded=True)
