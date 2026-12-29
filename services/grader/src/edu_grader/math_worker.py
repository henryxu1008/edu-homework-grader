from __future__ import annotations

import json
import sys


def evaluate_in_worker(request: dict[str, object]) -> dict[str, bool | str]:
    from .math_symbolic import evaluate_normalized_expression, proves_permutation

    student = _ast(request["student_ast"])
    expected = _ast(request["expected_ast"])
    variables = request["variables"]
    if not isinstance(variables, list) or len(variables) > 10:
        raise ValueError("worker requires a bounded list of variables")
    required_form = request["required_form"]
    if (
        required_form is None
        and request["form_score"] == 0
        and proves_permutation(student, expected, variables)
    ):
        return {"equivalent": True, "form_ok": True, "method": "permutation"}

    equivalent, form_ok = evaluate_normalized_expression(
        student, expected, variables, required_form
    )
    return {"equivalent": equivalent, "form_ok": form_ok, "method": "sympy"}


def _apply_resource_limits(cpu_seconds: int, memory_bytes: int) -> None:
    try:
        import resource
    except ImportError:
        return
    resource.setrlimit(resource.RLIMIT_CPU, (cpu_seconds, cpu_seconds))
    resource.setrlimit(resource.RLIMIT_AS, (memory_bytes, memory_bytes))


def _ast(value: object) -> dict[str, object]:
    if not isinstance(value, dict):
        raise ValueError("worker requires normalized AST objects")
    return value


if __name__ == "__main__":
    _apply_resource_limits(int(sys.argv[1]), int(sys.argv[2]))
    verdict = evaluate_in_worker(json.load(sys.stdin.buffer))
    sys.stdout.buffer.write(json.dumps(verdict).encode())
