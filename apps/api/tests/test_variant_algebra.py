"""Offline M2 regression tests use the real bounded MathJSON normalizer."""

import json

import pytest
from edu_grader.math_ast import grade_mathjson_expression
from edu_grader.mathjson import normalize_mathjson
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from test_question_verification import finding_codes, generation_draft, verify_current_revision

from edu_grader_api.models import Base
from edu_grader_api.services.variant_algebra import verify_algebra
from edu_grader_api.services.verification_budget import (
    VerificationBudgetExceeded,
    VerificationDependencyTimeout,
)

WRONG = "variant_math_incorrect"
UNKNOWN = "variant_math_unverified"


class LocalNormalizer:
    def __init__(self):
        self.calls = 0

    def normalize_math_answer(self, answer):
        self.calls += 1
        return normalize_mathjson(answer["mathjson"], answer["variables"])


def candidate(prompt, text, expected, variables=("x",)):
    return {
        "question_type": "M2",
        "policy_version": "2",
        "prompt": prompt,
        "rule_json": {"expected": expected, "variables": list(variables)},
        "verification_assertions": {
            "final_answer_text": text,
            "final_answer_mathjson": json.dumps(expected),
            "declared_max_score": 1,
        },
        "explanation": "Final answer: " + text,
    }


@pytest.mark.parametrize(
    "expected",
    [
        ["Multiply", -3, "q"],
        ["Multiply", "q", -3],
        ["Multiply", ["Negate", 3], "q"],
        ["Multiply", 3, ["Negate", "q"]],
        ["Multiply", ["Negate", "q"], 3],
        ["Negate", ["Multiply", 3, "q"]],
    ],
)
def test_valid_negative_coefficient_encodings(expected):
    row = candidate("展开并合并同类项：2(q+1)−5q−2。", "-3q", expected, "q")
    assert verify_algebra(row, LocalNormalizer()) is None


@pytest.mark.parametrize(
    "expected",
    [
        ["Multiply", ["Negate", 3], ["Negate", "q"]],
        ["Multiply", -3, ["Negate", "q"]],
        ["Multiply", "q", "q"],
        ["Multiply", 3],
        ["Multiply", True, "q"],
        ["Multiply", -3, "v"],
        ["Negate", ["Multiply", 3, "q"], 1],
        ["Negate", ["Multiply", "q", ["Add", 1, 2]]],
    ],
)
def test_wrong_sign_and_illegal_products_cannot_pass(expected):
    row = candidate("化简：2q−5q", "-3q", expected, "q")
    assert verify_algebra(row, LocalNormalizer()) in {UNKNOWN, WRONG}


def test_sides_in_guided_format_and_degenerate_polygon():
    prompt = "一个五边形的各边长分别为 3x+2、2x、x+1、2x+1、x。用最简整式表示周长。"
    row = candidate(prompt, "9x+4", ["Add", ["Multiply", 9, "x"], 4])
    assert verify_algebra(row, LocalNormalizer()) is None
    row["prompt"] = "一个五边形的各边长分别为 5x+4、x、x、x、x。用最简整式表示周长。"
    assert verify_algebra(row, LocalNormalizer()) == WRONG


def test_oversized_rule_fails_before_normalization():
    grader = LocalNormalizer()
    row = candidate("化简：x+x", "2x", ["Multiply", 2, "x"])
    row["rule_json"]["expected"] = ["Add"] + ["x"] * 5000
    assert verify_algebra(row, grader) == UNKNOWN
    assert grader.calls == 0


@pytest.mark.parametrize(
    ("prompt", "text", "expected", "variables"),
    [
        ("化简：−2（x－4）＋7x", "5x+8", ["Add", ["Multiply", 5, "x"], 8], "x"),
        (
            "用乘法分配律展开并合并同类项，系数用整数。求化简：4(3x-5)-2(x+1)。",
            "10x-22",
            ["Add", ["Multiply", 10, "x"], -22],
            "x",
        ),
        (
            "化简含一个字母的整式，正确处理括号前的负号。计算：化简 4k-(2k-5)-(k+1)。",
            "k+4",
            ["Add", ["Multiply", 1, "k"], 4],
            "k",
        ),
        (
            "化简并合并同类项：4a-6b+9a+b。",
            "13a - 5b",
            ["Add", ["Multiply", -5, "b"], ["Multiply", "a", 13]],
            "ab",
        ),
        ("化简：x - 2x", "-x", ["Negate", "x"], "x"),
        (
            "展开并合并同类项：3(x+1)-2(y+2)",
            "3x-2y-1",
            ["Add", ["Multiply", 3, "x"], ["Add", ["Negate", ["Multiply", 2, "y"]], -1]],
            "xy",
        ),
        ("化简：3x+12-3x", "12", "12", ""),
        ("化简：2x-(x+x)", "0", 0, "x"),
        (
            "化简：同底数幂相乘。\\n\\n将下式化为最简形式（只用正整数指数）：a^4 × a^5",
            "a^9",
            ["Power", "a", 9],
            "a",
        ),
        ("化简：7p^2 × 3p^4", "21p^6", ["Multiply", 21, ["Power", "p", 6]], "p"),
        ("化简：3*x^2*x^5*2x^3", "6x^10", ["Multiply", 6, ["Power", "x", 10]], "x"),
        (
            "一个三角形的各边长分别为 2x、x+1、x+3。用最简整式表示周长。",
            "4x+4",
            ["Add", ["Multiply", 4, "x"], 4],
            "x",
        ),
        (
            "一个梯形四条边的代数式分别是 2p+6，p-3，3p，p+1。用最简整式表示这个梯形的周长。",
            "7p+4",
            ["Add", ["Multiply", 7, "p"], 4],
            "p",
        ),
        (
            "一个四边形四条边的代数式分别是 5m-2，m+4，2m，m-1。用最简整式表示这个四边形的周长。",
            "9m+1",
            ["Add", ["Multiply", 9, "m"], 1],
            "m",
        ),
    ],
)
def test_correct_integer_simplifications(prompt, text, expected, variables):
    grader = LocalNormalizer()
    assert verify_algebra(candidate(prompt, text, expected, variables), grader) is None
    assert grader.calls == 1


@pytest.mark.parametrize(
    ("prompt", "text", "expected", "variables"),
    [
        ("化简：4(3x-5)-2(x+1)", "10x-18", ["Add", ["Multiply", 10, "x"], -18], "x"),
        ("化简：8m-(3m-4)", "5m-4", ["Add", ["Multiply", 5, "m"], -4], "m"),
        ("化简：x+x", "x+x", ["Add", "x", "x"], "x"),
        ("化简：x+x+y-1", "2x+y-1", ["Add", "x", ["Add", "x", "y"], -1], "xy"),
        ("化简：3(x+1)", "3x+3", ["Multiply", 3, ["Add", "x", 1]], "x"),
        ("化简：2x+3x", "5x", ["Add", ["Multiply", 2, "x"], ["Multiply", 3, "x"]], "x"),
        ("化简：7p^2×3p^4", "21p^6", ["Multiply", 21, ["Multiply", 1, "p"]], "p"),
        ("化简：7p^2×3p^4", "21p", ["Multiply", 21, "p"], "p"),
        ("化简：7p^2×3p^4", "21p^6", ["Multiply", 21, ["Power", "p", 5]], "p"),
        (
            "一个三角形三边的代数式分别是 3a，2a+1，a-4。用最简整式表示这个三角形的周长。",
            "6a-3",
            ["Add", ["Multiply", 6, "a"], -3],
            "a",
        ),
        ("三角形的各边长分别为 x, x, 2x。求周长。", "4x", ["Multiply", 4, "x"], "x"),
        ("三角形的各边长分别为 x-4, 4-x, 1。求周长。", "1", 1, "x"),
        (
            "一个八边形八条边的代数式分别是 2t-1，t+5，3t，t-2，2t+4，t，t-3，6。用最简整式表示这个八边形的周长。",
            "10t+9",
            ["Add", ["Multiply", 10, "t"], 9],
            "t",
        ),
    ],
)
def test_reject_even_self_consistent_rule_and_assertion_errors(prompt, text, expected, variables):
    assert verify_algebra(candidate(prompt, text, expected, variables), LocalNormalizer()) == WRONG


def test_asserted_mathjson_checked_even_when_text_and_scoring_rule_are_right():
    row = candidate("化简：a^4 × a^5", "a^9", ["Power", "a", 9], "a")
    row["verification_assertions"]["final_answer_mathjson"] = '["Power","a",2]'
    assert verify_algebra(row, LocalNormalizer()) == WRONG


def test_consistent_but_wrong_exponent_is_detected_in_the_variant_workflow():
    class OfflineGrader(LocalNormalizer):
        def grade(self, kind, rule, answer, *, policy_version):
            assert (kind, policy_version) == ("M2", "2")
            return grade_mathjson_expression(
                student_mathjson=answer["mathjson"],
                expected_mathjson=rule["expected"],
                variables=rule["variables"],
                required_form=None,
                form_score=0,
                max_score=1,
            )

    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        row = candidate("化简：7p^2 × 3p^4", "21p^6", ["Multiply", 21, "p"], "p")
        draft = generation_draft(
            session,
            candidate_json=row,
            allowed_question_types=["M2"],
            prompt_version="generator-v1",
        )
        grader = OfflineGrader()
        # Both generated MathJSON fields agree. The ordinary rule probes alone
        # cannot establish that they encode the actual problem.
        before = verify_current_revision(session, draft=draft, grader_client=grader)
        assert not finding_codes(before)
        draft.job.distribution_json = {
            "variant_source": {
                "assignment_id": str(draft.id),
                "assignment_item_id": str(draft.job_id),
            }
        }
        after = verify_current_revision(session, draft=draft, grader_client=grader)
        assert finding_codes(after) == {WRONG}


@pytest.mark.parametrize(
    "prompt",
    [
        "解方程：2x+1=3",
        "若 x=2，化简：x+x。",
        "化简：x/2+x",
        "化简：6x/2y",
        "化简：6x/(-2)y",
        "化简：6x/(-2)(y+1)",
        "化简：6x÷0",
        "化简：6x÷x",
        "化简：(6x+1)÷3",
        "化简：x^y",
        "化简：x^2^3",
        "化简：(2x+3y+1)^10",
        "三角形的各边长分别为 x、y、x，其中 x>y>0，且 x=1。求周长。",
        "三角形的各边长分别为 x、y、x，其中 x>0，且 y=z+1。求周长。",
        "三角形的各边长分别为 x、x、x，其中 x>x>0。求周长。",
        "化简：x^-3*x^4",
        "化简：x^10000000",
        "化简：x**(2**300)",
        "化简：f(x)",
        "化简：__import__('os')",
        "化简：x.y",
        "化简：2x；x+1",
        "化简：x+1e+2",
        "化简：" + "1" * 1_000 + "x",
        "化简：99999(99999x)",
        "化简：x+y+z",
        "化简：x" + "+x" * 45,
        "正方形的边长为 x，求面积。",
    ],
)
def test_unsupported_or_oversized_prompts_do_not_reach_grader(prompt):
    grader = LocalNormalizer()
    assert verify_algebra(candidate(prompt, "2x", ["Multiply", 2, "x"]), grader) == UNKNOWN
    assert grader.calls == 0


def test_unavailable_or_malformed_data_fails_closed():
    row = candidate("化简：x^8 × x^7", "x^15", ["Power", "x", 15])
    assert verify_algebra(row, LocalNormalizer()) == UNKNOWN  # exceeds the Grader's exponent limit
    row = candidate("化简：x+x", "2x", ["Multiply", 2, "x"])
    assert verify_algebra(row, None) == UNKNOWN
    row["verification_assertions"]["final_answer_mathjson"] = "{"
    assert verify_algebra(row, LocalNormalizer()) == UNKNOWN
    row["verification_assertions"] = None
    assert verify_algebra(row, LocalNormalizer()) == UNKNOWN


@pytest.mark.parametrize(
    "error",
    [VerificationBudgetExceeded("duplicate_check"), VerificationDependencyTimeout("normalizer")],
)
def test_budget_exhaustion_propagates_to_the_production_wrapper(error):
    class Exhausted:
        def normalize_math_answer(self, _):
            raise error

    with pytest.raises(type(error)):
        verify_algebra(candidate("化简：x+x", "2x", ["Multiply", 2, "x"]), Exhausted())


@pytest.mark.parametrize(
    ("prompt", "text", "expected", "variables"),
    [
        ("化简：3b^2+2b-(3b^2-4b+5)", "6b-5", ["Add", ["Multiply", 6, "b"], -5], "b"),
        ("化简：(6u - 9v + 12)÷3 - u + 2v", "u-v+4", ["Add", "u", ["Multiply", -1, "v"], 4], "uv"),
        ("化简：(-3m^4)×(2m^2)", "-6m^6", ["Multiply", -6, ["Power", "m", 6]], "m"),
        (
            "化简：p^3×q^2×p^2×q^4",
            "p^5q^6",
            ["Multiply", ["Power", "p", 5], ["Power", "q", 6]],
            "pq",
        ),
        ("化简：(-t)^4×t", "t^5", ["Power", "t", 5], "t"),
        ("展开并合并同类项：r^3×(2r^5-3r^2)+3r^5", "2r^8", ["Multiply", 2, ["Power", "r", 8]], "r"),
        (
            "一个三角形的各边长分别为 x+2、x+3、x+4，其中 x>0。用最简整式表示周长。",
            "3x+9",
            ["Add", ["Multiply", 3, "x"], 9],
            "x",
        ),
        (
            "一个四边形的各边长分别为 2(a+1)、a+3、2a+1、a+2，其中 a>0。用最简整式表示周长。",
            "6a+8",
            ["Add", ["Multiply", 6, "a"], 8],
            "a",
        ),
        (
            "一个五边形的各边长分别为 x+y+2、x-y+2、x+1、y+1、x+1，其中 x>y>0。用最简整式表示周长。",
            "4x+y+7",
            ["Add", ["Multiply", 4, "x"], "y", 7],
            "xy",
        ),
        (
            "一个六边形的各边长分别为 t^2+t+1、t^2+2、2t^2+1、t+3、t^2+t+2、t^2+3，其中 t>0。用最简整式表示周长。",
            "6t^2+3t+12",
            ["Add", ["Multiply", 6, ["Power", "t", 2]], ["Multiply", 3, "t"], 12],
            "t",
        ),
        (
            "一个八边形的各边长分别为 a+2b、2a+b、3a-b、2(b+1)、a+3、2a-1、b+2、a+b，其中 a>1，且 b=a+1。用只含 a 的最简整式表示周长。",
            "16a+12",
            ["Add", ["Multiply", 16, "a"], 12],
            "a",
        ),
        (
            "化简：(-x)^3×2y^4×x",
            "-2y^4*x^4",
            ["Negate", ["Multiply", 2, ["Power", "x", 4], ["Power", "y", 4]]],
            "xy",
        ),
        (
            "三角形的各边长分别为 x^2-4x+5、x^2-4x+5、1，其中 x>0。求周长。",
            "2x^2-8x+11",
            ["Add", ["Multiply", 2, ["Power", "x", 2]], ["Multiply", -8, "x"], 11],
            "x",
        ),
    ],
)
def test_extended_problems_and_matching_but_wrong_answers(prompt, text, expected, variables):
    assert verify_algebra(candidate(prompt, text, expected, variables), LocalNormalizer()) is None
    assert verify_algebra(candidate(prompt, "0", 0, variables), LocalNormalizer()) == WRONG


@pytest.mark.parametrize(
    ("prompt", "text", "expected"),
    [
        (
            "三角形的各边长分别为 x、x、2，其中 x>0。求周长。",
            "2x+2",
            ["Add", ["Multiply", 2, "x"], 2],
        ),
        ("三角形的各边长分别为 x、x、2x，其中 x>0。求周长。", "4x", ["Multiply", 4, "x"]),
        ("三角形的各边长分别为 x、y、x-y，其中 x>y>0。求周长。", "2x", ["Multiply", 2, "x"]),
        (
            "三角形的各边长分别为 x、x、x^2，其中 x>0。求周长。",
            "x^2+2x",
            ["Add", ["Power", "x", 2], ["Multiply", 2, "x"]],
        ),
        (
            "三角形的各边长分别为 x、x、x^2-2x+1，其中 x>0。求周长。",
            "x^2+1",
            ["Add", ["Power", "x", 2], 1],
        ),
        (
            "三角形的各边长分别为 x、y、x，其中 x>0，且 y=x+1。求周长。",
            "3x+1",
            ["Add", ["Multiply", 3, "x"], 1],
        ),
        ("化简：x^3×y^2", "x^3y^2", ["Multiply", "x", ["Power", "x", 2], ["Power", "y", 2]]),
        ("化简：x^3×y^2", "x^3y^2", ["Multiply", ["Power", "x", 2], ["Power", "y", 3]]),
        ("化简：x^3×y^2", "xx^2y^2", ["Multiply", ["Power", "x", 3], ["Power", "y", 2]]),
        ("化简：(-x)^2×x", "-x^3", ["Negate", ["Power", "x", 3]]),
    ],
)
def test_invalid_geometry_or_bad_products_are_blocked(prompt, text, expected):
    assert verify_algebra(candidate(prompt, text, expected, "xy"), LocalNormalizer()) in {
        WRONG,
        UNKNOWN,
    }


def test_signed_integer_division_requires_a_simplified_text_answer():
    row = candidate("化简：(6x-12)÷(-3)+3x", "x+4", ["Add", "x", 4])
    assert verify_algebra(row, LocalNormalizer()) is None
    for text in ("1x+4", "x+2+2", "x+4+", "x+4+0"):
        row["verification_assertions"]["final_answer_text"] = text
        assert verify_algebra(row, LocalNormalizer()) in {WRONG, UNKNOWN}
