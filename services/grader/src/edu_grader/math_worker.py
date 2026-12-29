from __future__ import annotations

import json
import sys


def evaluate_in_worker(request: dict[str, object]) -> tuple[bool, bool]:
    from .math_ast import evaluate_normalized_expression

    return evaluate_normalized_expression(
        student_ast=_ast(request["student_ast"]),
        expected_ast=_ast(request["expected_ast"]),
        variables=list(request["variables"]),
        required_form=request["required_form"],
    )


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
    equivalent, form_ok = evaluate_in_worker(json.load(sys.stdin.buffer))
    sys.stdout.buffer.write(json.dumps({"equivalent": equivalent, "form_ok": form_ok}).encode())
