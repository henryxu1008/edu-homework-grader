from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any, Literal

import sympy as sp
from pydantic import BaseModel, Field

from .math_symbolic import (
    MAX_ARGS as MAX_ARGS,
    MAX_DEPTH as MAX_DEPTH,
    MAX_NODES as MAX_NODES,
    build_expression,
    evaluate_normalized_expression,
    is_expanded_ast as is_expanded_ast,
)
from .mathjson import MathJsonValidationError, normalize_mathjson
from .models import Criterion, Feedback, GradingResult


class NumericGradeRequest(BaseModel):
    student_answer: str = Field(max_length=100)
    expected_answer: str = Field(max_length=100)
    tolerance: str = Field(default="0", max_length=100)
    max_score: float = Field(default=1, gt=0, le=100)


class ExpressionGradeRequest(BaseModel):
    student: dict[str, Any]
    expected: dict[str, Any]
    variables: list[str] = Field(default_factory=list, max_length=10)
    required_form: Literal["expanded"] | None = None
    form_score: float = Field(default=0, ge=0, le=100)
    max_score: float = Field(default=1, gt=0, le=100)


def grade_numeric(request: NumericGradeRequest) -> GradingResult:
    if not request.student_answer.strip():
        return GradingResult(
            decision="auto_rejected",
            score=0.0,
            max_score=request.max_score,
            confidence=1.0,
            criteria=[
                Criterion(
                    code="numeric_value",
                    score=0.0,
                    max_score=request.max_score,
                    passed=False,
                    evidence="No numeric answer was provided.",
                )
            ],
            feedback=[Feedback(type="value", message="未提供数值答案。")],
        )
    try:
        student = Decimal(request.student_answer.strip())
        expected = Decimal(request.expected_answer.strip())
        tolerance = Decimal(request.tolerance.strip())
    except InvalidOperation as exc:
        raise ValueError("Numeric answers and tolerance must be valid decimal values") from exc

    if not student.is_finite() or not expected.is_finite() or not tolerance.is_finite():
        raise ValueError("NaN and infinite values are not supported")
    if tolerance < 0:
        raise ValueError("Tolerance cannot be negative")

    matched = abs(student - expected) <= tolerance
    score = request.max_score if matched else 0.0
    return GradingResult(
        decision="auto_accepted" if matched else "auto_rejected",
        score=score,
        max_score=request.max_score,
        confidence=1.0,
        criteria=[
            Criterion(
                code="numeric_value",
                score=score,
                max_score=request.max_score,
                passed=matched,
                evidence=f"Absolute error is {abs(student - expected)}; tolerance is {tolerance}.",
            )
        ],
        feedback=[] if matched else [Feedback(type="value", message="数值不在允许误差范围内。")],
    )


def grade_expression(request: ExpressionGradeRequest) -> GradingResult:
    if request.form_score > request.max_score:
        raise ValueError("form_score cannot exceed max_score")

    student = build_expression(request.student, request.variables)
    expected = build_expression(request.expected, request.variables)

    difference = sp.cancel(sp.together(student - expected))
    equivalent = difference == 0
    form_ok = request.required_form is None or sp.expand(student) == student

    correctness_max = request.max_score - request.form_score
    correctness_score = correctness_max if equivalent else 0.0
    awarded_form_score = request.form_score if equivalent and form_ok else 0.0
    total = correctness_score + awarded_form_score

    if equivalent and form_ok:
        decision = "auto_accepted"
    elif equivalent:
        decision = "partial"
    else:
        decision = "auto_rejected"

    feedback: list[Feedback] = []
    if not equivalent:
        feedback.append(Feedback(type="correctness", message="表达式与标准答案不等价。"))
    elif not form_ok:
        feedback.append(Feedback(type="form", message="结果等价，但未按题目要求展开。"))

    criteria = [
        Criterion(
            code="algebraic_equivalence",
            score=correctness_score,
            max_score=correctness_max,
            passed=equivalent,
            evidence=(
                "The bounded symbolic difference simplified to zero."
                if equivalent
                else "The bounded symbolic difference did not simplify to zero."
            ),
        )
    ]
    if request.form_score > 0:
        criteria.append(
            Criterion(
                code="required_form",
                score=awarded_form_score,
                max_score=request.form_score,
                passed=form_ok,
                evidence=(
                    "The answer is in the required expanded form."
                    if form_ok
                    else "The answer is algebraically correct but not expanded."
                ),
            )
        )

    return GradingResult(
        decision=decision,
        score=total,
        max_score=request.max_score,
        confidence=0.99,
        criteria=criteria,
        feedback=feedback,
    )


def grade_mathjson_expression(
    *,
    student_mathjson: object,
    expected_mathjson: object,
    variables: list[str],
    required_form: Literal["expanded"] | None,
    form_score: float,
    max_score: float,
) -> GradingResult:
    if form_score > max_score:
        raise ValueError("form_score cannot exceed max_score")
    try:
        student_ast = normalize_mathjson(student_mathjson, variables)
        expected_ast = normalize_mathjson(expected_mathjson, variables)
    except MathJsonValidationError as error:
        return mathjson_review_result(error, max_score)

    return grade_normalized_expression(
        student_ast=student_ast,
        expected_ast=expected_ast,
        variables=variables,
        required_form=required_form,
        form_score=form_score,
        max_score=max_score,
    )


def grade_normalized_expression(
    *,
    student_ast: dict[str, object],
    expected_ast: dict[str, object],
    variables: list[str],
    required_form: Literal["expanded"] | None,
    form_score: float,
    max_score: float,
) -> GradingResult:
    if form_score > max_score:
        raise ValueError("form_score cannot exceed max_score")

    equivalent, form_ok = evaluate_normalized_expression(
        student_ast, expected_ast, variables, required_form
    )
    return normalized_expression_result(
        equivalent=equivalent, form_ok=form_ok, form_score=form_score, max_score=max_score
    )


def normalized_expression_result(
    *,
    equivalent: bool,
    form_ok: bool,
    form_score: float,
    max_score: float,
    permutation_proof: bool = False,
) -> GradingResult:
    """Apply the rule to a completed evaluation without inspecting either expression."""
    correctness_max = max_score - form_score
    correctness_score = correctness_max if equivalent else 0.0
    awarded_form_score = form_score if equivalent and form_ok else 0.0
    total = correctness_score + awarded_form_score

    criteria = [
        Criterion(
            code="algebraic_equivalence",
            score=correctness_score,
            max_score=correctness_max,
            passed=equivalent,
            evidence=(
                "The validated expressions match up to reordering sums and products."
                if permutation_proof
                else "The bounded symbolic difference simplified to zero."
                if equivalent
                else "The bounded symbolic difference did not simplify to zero."
            ),
        )
    ]
    feedback: list[Feedback] = []
    if not equivalent:
        feedback.append(Feedback(type="correctness", message="表达式与标准答案不等价。"))
    elif not form_ok:
        feedback.append(Feedback(type="form", message="结果等价，但未按题目要求展开。"))
    if form_score > 0:
        criteria.append(
            Criterion(
                code="required_form",
                score=awarded_form_score,
                max_score=form_score,
                passed=form_ok,
                evidence=(
                    "The answer is in the required expanded form."
                    if form_ok
                    else "The answer is algebraically correct but not expanded."
                ),
            )
        )

    return GradingResult(
        decision="auto_accepted"
        if equivalent and form_ok
        else "partial"
        if equivalent
        else "auto_rejected",
        score=total,
        max_score=max_score,
        confidence=0.99,
        criteria=criteria,
        feedback=feedback,
    )


def mathjson_review_result(error: MathJsonValidationError, max_score: float) -> GradingResult:
    return GradingResult(
        decision="needs_review",
        score=0,
        max_score=max_score,
        confidence=0,
        requires_review=True,
        criteria=[
            Criterion(
                code=error.code,
                score=0,
                max_score=max_score,
                passed=False,
                evidence=str(error),
            )
        ],
        feedback=[Feedback(type="math_input", message="该数学表达式需要教师复核。")],
    )
