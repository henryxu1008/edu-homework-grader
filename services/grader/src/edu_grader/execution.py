from __future__ import annotations

import json
import os
import subprocess
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, ConfigDict

from .math_ast import normalized_expression_result
from .models import Criterion, Feedback, GradingResult


@dataclass(frozen=True)
class MathExecutionLimits:
    cpu_seconds: int
    memory_bytes: int
    timeout_seconds: float


def load_math_execution_limits(environment: Mapping[str, str] | None = None) -> MathExecutionLimits:
    values = os.environ if environment is None else environment
    return MathExecutionLimits(
        cpu_seconds=int(values.get("GRADER_MATH_CPU_SECONDS", "2")),
        memory_bytes=int(values.get("GRADER_MATH_MEMORY_BYTES", "536870912")),
        timeout_seconds=float(values.get("GRADER_MATH_TIMEOUT_SECONDS", "5")),
    )


class _MathVerdict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    equivalent: bool
    form_ok: bool
    method: Literal["sympy", "permutation"]


def _unique_fields(pairs: list[tuple[str, object]]) -> dict[str, object]:
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("ambiguous math verdict")
    return fields


def _worker_command(limits: MathExecutionLimits) -> list[str]:
    return [
        sys.executable,
        "-m",
        "edu_grader.math_worker",
        str(limits.cpu_seconds),
        str(limits.memory_bytes),
    ]


def run_math_expression(request: dict[str, object], limits: MathExecutionLimits) -> GradingResult:
    try:
        form_score = float(request["form_score"])
        max_score = float(request["max_score"])
        if form_score > max_score:
            raise ValueError("form_score cannot exceed max_score")
        # communicate() drains while the child runs. run() kills and reaps it on timeout,
        # including a child that wrote only part of its message or never closed stdout.
        completed = subprocess.run(
            _worker_command(limits),
            input=json.dumps(request, allow_nan=False).encode(),
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=limits.timeout_seconds,
            check=False,
        )
        if completed.returncode < 0 or (completed.returncode == 0 and not completed.stdout):
            return _review_result(
                "execution_resource_limit", "数学判分未能在资源限制内完成。", request
            )
        # A valid prefix is never a verdict after a crash. The worker cannot choose
        # the score, review flag or teacher-facing message.
        if completed.returncode != 0 or len(completed.stdout) > 128:
            return _review_result("execution_failure", "数学判分执行失败。", request)
        verdict = _MathVerdict.model_validate(
            json.loads(completed.stdout, object_pairs_hook=_unique_fields)
        )
        if request["required_form"] is None and not verdict.form_ok:
            raise ValueError("unexpected form failure")
        if verdict.method == "permutation" and (
            not verdict.equivalent or request["required_form"] is not None or form_score != 0
        ):
            raise ValueError("inconsistent permutation proof")
        return normalized_expression_result(
            equivalent=verdict.equivalent,
            form_ok=verdict.form_ok,
            form_score=form_score,
            max_score=max_score,
            permutation_proof=verdict.method == "permutation",
        )
    except subprocess.TimeoutExpired:
        return _review_result("execution_timeout", "数学判分超过时间限制。", request)
    except (OSError, subprocess.SubprocessError, KeyError, TypeError, ValueError, RuntimeError):
        return _review_result("execution_failure", "数学判分执行失败。", request)


def _review_result(code: str, message: str, request: dict[str, object]) -> GradingResult:
    max_score = float(request.get("max_score", 1))
    return GradingResult(
        decision="needs_review",
        score=0,
        max_score=max_score,
        confidence=0,
        requires_review=True,
        criteria=[
            Criterion(code=code, score=0, max_score=max_score, passed=False, evidence=message)
        ],
        feedback=[Feedback(type="execution", message=message)],
    )
