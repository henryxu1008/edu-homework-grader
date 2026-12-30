import os
import subprocess
import sys
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

import edu_grader.execution as execution
import edu_grader.main as grader_main
from edu_grader.execution import (
    MathExecutionLimits,
    load_math_execution_limits,
    run_math_expression,
)
from edu_grader.main import app
from edu_grader.models import GradingResult


def _limits() -> MathExecutionLimits:
    return MathExecutionLimits(cpu_seconds=1, memory_bytes=134_217_728, timeout_seconds=5)


def _request() -> dict[str, object]:
    return {
        "student_ast": {
            "type": "add",
            "args": [{"type": "symbol", "name": "x"}, {"type": "number", "value": "1"}],
        },
        "expected_ast": {
            "type": "add",
            "args": [{"type": "number", "value": "1"}, {"type": "symbol", "name": "x"}],
        },
        "variables": ["x"],
        "required_form": None,
        "form_score": 0,
        "max_score": 1,
    }


def test_math_worker_returns_deterministic_result() -> None:
    result = run_math_expression(_request(), _limits())

    assert result.decision == "auto_accepted"
    assert result.score == 1
    assert "reordering" in result.criteria[0].evidence


def test_execution_limits_have_safe_defaults_and_allow_environment_overrides() -> None:
    assert load_math_execution_limits({}) == MathExecutionLimits(
        cpu_seconds=2, memory_bytes=536_870_912, timeout_seconds=5.0
    )
    assert load_math_execution_limits(
        {
            "GRADER_MATH_CPU_SECONDS": "2",
            "GRADER_MATH_MEMORY_BYTES": "268435456",
            "GRADER_MATH_TIMEOUT_SECONDS": "3.5",
        }
    ) == MathExecutionLimits(cpu_seconds=2, memory_bytes=268_435_456, timeout_seconds=3.5)


def _use_test_worker(monkeypatch, program: str) -> None:
    monkeypatch.setattr(
        execution, "_worker_command", lambda _: [sys.executable, "-S", "-c", program]
    )


def _assert_review(result: GradingResult, code: str) -> None:
    assert result.decision == "needs_review"
    assert result.requires_review is True
    assert result.score == result.confidence == 0
    assert result.max_score == result.criteria[0].max_score == 7
    assert result.criteria[0].passed is False
    assert result.criteria[0].code == code
    assert result.feedback[0].type == "execution"
    assert result.feedback[0].message


def test_worker_start_failure_becomes_review(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(execution, "_worker_command", lambda _: [str(tmp_path / "missing")])
    _assert_review(
        run_math_expression({**_request(), "max_score": 7}, _limits()), "execution_failure"
    )


def test_stdio_thread_start_failure_becomes_review(monkeypatch) -> None:
    def fail_start(*args, **kwargs):
        raise RuntimeError("cannot start a new thread")

    monkeypatch.setattr(subprocess, "run", fail_start)
    _assert_review(
        run_math_expression({**_request(), "max_score": 7}, _limits()), "execution_failure"
    )


@pytest.mark.parametrize(
    ("program", "code"),
    [
        ("pass", "execution_resource_limit"),
        ("raise SystemExit(3)", "execution_failure"),
        (
            """print('{"equivalent":true,"form_ok":true,"method":"sympy"}'); raise SystemExit(1)""",
            "execution_failure",
        ),
        ("""print('{"equivalent":')""", "execution_failure"),
        (
            """print('{"equivalent":false,"equivalent":true,"form_ok":true,"method":"sympy"}')""",
            "execution_failure",
        ),
        ("""print('{"equivalent":1,"form_ok":true,"method":"sympy"}')""", "execution_failure"),
        (
            """print('{"equivalent":true,"form_ok":true,"method":"sympy","score":7}')""",
            "execution_failure",
        ),
        ("""print('{"equivalent":true,"form_ok":false,"method":"sympy"}')""", "execution_failure"),
        (
            """print('{"equivalent":false,"form_ok":true,"method":"permutation"}')""",
            "execution_failure",
        ),
        (
            """print('{"equivalent":true,"form_ok":true,"method":"sympy"}' + ' ' * (1024 * 1024))""",
            "execution_failure",
        ),
    ],
)
def test_missing_corrupt_oversized_or_uncommitted_verdict_is_never_scored(
    monkeypatch, program, code
) -> None:
    _use_test_worker(monkeypatch, program)
    _assert_review(run_math_expression({**_request(), "max_score": 7}, _limits()), code)


@pytest.mark.skipif(os.name != "posix", reason="POSIX signal exit status")
def test_signal_exit_discards_a_flushed_verdict(monkeypatch) -> None:
    _use_test_worker(
        monkeypatch,
        """import os, signal
print('{"equivalent":true,"form_ok":true,"method":"sympy"}', flush=True)
os.kill(os.getpid(), signal.SIGKILL)
""",
    )
    _assert_review(
        run_math_expression({**_request(), "max_score": 7}, _limits()), "execution_resource_limit"
    )


@pytest.mark.parametrize(
    ("verdict", "decision", "score"),
    [
        ('{"equivalent":true,"form_ok":true,"method":"sympy"}', "auto_accepted", 7),
        ('{"equivalent":true,"form_ok":false,"method":"sympy"}', "partial", 5),
        ('{"equivalent":false,"form_ok":true,"method":"sympy"}', "auto_rejected", 0),
    ],
)
def test_symbolic_verdict_uses_original_form_and_score_rule(monkeypatch, verdict, decision, score):
    _use_test_worker(monkeypatch, f"print({verdict!r})")
    result = run_math_expression(
        {**_request(), "max_score": 7, "required_form": "expanded", "form_score": 2}, _limits()
    )
    assert result.decision == decision
    assert result.score == score
    assert result.max_score == 7
    assert result.requires_review is False
    assert [criterion.max_score for criterion in result.criteria] == [5, 2]


def test_timeout_reaps_child_and_closes_pipes_even_after_partial_output(monkeypatch) -> None:
    _use_test_worker(monkeypatch, "import time; print('{', flush=True); time.sleep(30)")
    processes = []
    popen = subprocess.Popen

    def capture_process(*args, **kwargs):
        processes.append(popen(*args, **kwargs))
        return processes[-1]

    monkeypatch.setattr(subprocess, "Popen", capture_process)
    result = run_math_expression(
        {**_request(), "max_score": 7}, replace(_limits(), timeout_seconds=0.5)
    )

    _assert_review(result, "execution_timeout")
    (process,) = processes
    assert process.returncode is not None
    assert process.stdin.closed and process.stdout.closed


def test_normalizer_endpoint_returns_ast_and_typed_error() -> None:
    with TestClient(app) as client:
        normalized = client.post(
            "/v1/normalize/mathjson", json={"mathjson": ["Add", "x", 1], "variables": ["x"]}
        )
        invalid = client.post(
            "/v1/normalize/mathjson", json={"mathjson": ["Assign", "x", 1], "variables": ["x"]}
        )

    assert normalized.status_code == 200
    assert normalized.json()["ast"]["type"] == "add"
    assert invalid.status_code == 422
    assert invalid.json()["code"] == "unsupported_operator"


def test_v2_endpoint_normalizes_before_starting_worker(monkeypatch) -> None:
    captured: dict[str, object] = {}

    def fake_run(request: dict[str, object], _: MathExecutionLimits) -> GradingResult:
        captured.update(request)
        return GradingResult(
            decision="auto_accepted",
            score=1,
            max_score=1,
            confidence=1,
            criteria=[],
            feedback=[],
        )

    monkeypatch.setattr(grader_main, "run_math_expression", fake_run)
    with TestClient(app) as client:
        response = client.post(
            "/v1/grade/math/expression-v2",
            json={
                "student_mathjson": ["Add", "x", 1],
                "expected_mathjson": ["Add", 1, "x"],
                "variables": ["x"],
                "max_score": 1,
            },
        )

    assert response.status_code == 200
    assert captured["student_ast"] == {
        "type": "add",
        "args": [{"type": "symbol", "name": "x"}, {"type": "number", "value": "1"}],
    }
    assert "student_mathjson" not in captured


@pytest.mark.parametrize(
    ("program", "code"),
    [
        ("import time; time.sleep(30)", "execution_timeout"),
        ("pass", "execution_resource_limit"),
        ("print('[]')", "execution_failure"),
    ],
)
def test_v2_endpoint_maps_worker_failures_to_review(monkeypatch, program, code) -> None:
    _use_test_worker(monkeypatch, program)
    if code == "execution_timeout":
        monkeypatch.setenv("GRADER_MATH_TIMEOUT_SECONDS", "0.2")
    with TestClient(app) as client:
        response = client.post(
            "/v1/grade/math/expression-v2",
            json={
                "student_mathjson": ["Add", "x", 1],
                "expected_mathjson": ["Add", 1, "x"],
                "variables": ["x"],
                "max_score": 7,
            },
        )

    assert response.status_code == 200
    _assert_review(GradingResult.model_validate(response.json()), code)
