from itertools import permutations

import pytest

from edu_grader.math_ast import (
    build_expression,
    grade_normalized_expression,
    normalized_expression_result,
)
from edu_grader.math_symbolic import proves_permutation
from edu_grader.math_worker import evaluate_in_worker
from edu_grader.mathjson import normalize_mathjson


def _compare_with_symbolic_grading(student, expected, required_form=None, form_score=0):
    variables = ["x", "y"]
    request = {
        "student_ast": normalize_mathjson(student, variables),
        "expected_ast": normalize_mathjson(expected, variables),
        "variables": variables,
        "required_form": required_form,
        "form_score": form_score,
        "max_score": 7,
    }
    # Only bounded, trusted fixtures run in the test process. This entry point
    # always uses the original SymPy cancellation and expansion checks.
    reference = grade_normalized_expression(**request)
    verdict = evaluate_in_worker(request)
    # Render both with the same evidence text to compare every scoring field.
    result = normalized_expression_result(
        equivalent=verdict["equivalent"],
        form_ok=verdict["form_ok"],
        form_score=form_score,
        max_score=7,
    )
    assert result == reference
    return verdict["method"]


@pytest.mark.parametrize("operator", ["Add", "Multiply"])
def test_reordering_proofs_agree_with_sympy_for_nested_operands_and_duplicates(operator):
    nested = "Multiply" if operator == "Add" else "Add"
    expected = [operator, "x", "y", "-12.5", [nested, 3, "y", "y"]]
    changed = [operator, "x", "y", "-12.5", [nested, 3, "x", "y"]]
    for order in permutations(["x", "y", "-12.5", [nested, "y", "y", 3]]):
        student = [operator, *order]
        assert _compare_with_symbolic_grading(student, expected) == "permutation"
        assert _compare_with_symbolic_grading(student, changed) == "sympy"


@pytest.mark.parametrize(
    ("student", "expected"),
    [
        (["Add", "x", "x"], ["Multiply", 2, "x"]),
        (["Add", "x", "x", "y"], ["Add", "x", "y", "y"]),
        (["Multiply", "x", "y"], ["Add", "x", "y"]),
        (["Multiply", ["Add", "x", "y"], 2], ["Add", "x", ["Multiply", "y", 2]]),
        (["Negate", "x"], ["Negate", "x"]),
        (["Power", "x", 2], ["Power", "x", 2]),
        (["Divide", "x", 2], ["Divide", "x", 2]),
        (["Rational", 1, 2], ["Rational", 1, 2]),
        ("1.00", "1"),
    ],
)
def test_structural_misses_and_non_permutation_operators_use_sympy(student, expected):
    assert _compare_with_symbolic_grading(student, expected) == "sympy"


@pytest.mark.parametrize(("form", "score"), [("expanded", 2), (None, 2), ("expanded", 0)])
def test_form_constraints_always_use_symbolic_path(form, score):
    expression = ["Multiply", 2, ["Add", "x", 3]]
    assert _compare_with_symbolic_grading(expression, expression, form, score) == "sympy"


_X = {"type": "symbol", "name": "x"}


@pytest.mark.parametrize(
    "invalid",
    [
        {"type": "symbol", "name": "y"},
        {"type": "number", "value": "9" * 65},
        {"type": "number", "value": 1},
        {"type": "add", "args": [_X]},
        {"type": "mul", "args": [_X] * 13},
        {"type": "add", "args": [{"type": "mul", "args": [_X] * 12}] * 10},
    ],
)
def test_identical_invalid_asts_never_bypass_bounded_validation(invalid):
    with pytest.raises(ValueError):
        build_expression(invalid, ["x"])
    with pytest.raises(ValueError):
        proves_permutation(invalid, invalid, ["x"])


def test_depth_and_variable_limits_are_also_checked_before_structural_acceptance():
    deep = _X
    for _ in range(21):
        deep = {"type": "add", "args": [_X, deep]}
    with pytest.raises(ValueError, match="depth"):
        proves_permutation(deep, deep, ["x"])
    with pytest.raises(ValueError, match="identifiers"):
        proves_permutation(_X, _X, ["x", "not valid"])
