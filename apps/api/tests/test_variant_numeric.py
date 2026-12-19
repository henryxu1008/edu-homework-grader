"""Regression cases for errors missed by self-consistency alone."""

import pytest

from edu_grader_api.services.variant_numeric import verify_numeric


def solve(prompt, expected, tolerance=0, topic=""):
    return verify_numeric(
        {
            "prompt": prompt,
            "knowledge_point": topic,
            "rule_json": {"expected": expected, "tolerance": tolerance},
            "verification_assertions": {"final_answer_text": str(expected)},
            "explanation": f"Final answer: {expected}",
        }
    )


@pytest.mark.parametrize(
    ("prompt", "value"),
    [
        ("计算：−4＋7−5。", -2),
        ("计算：（２＋３）×４。", 20),
        ("Calculate: (8 - 12) / 2.", -2),
        ("计算：0.1+0.2", 0.3),
        ("求 60 的 2/5 是多少？", 24),
        ("一件外套原价160元，现在打8折，现价多少元？", 128),
        ("一辆车匀速行驶3小时，共行驶了180千米，速度是多少千米每小时？", 60),
        ("一辆车每小时行驶60千米，匀速行驶3小时，共行驶多少千米？", 180),
        ("长方形长12米，宽8米，周长是多少米？", 40),
        ("数据：24、19、21、18、26、20、22、30，求算术平均数。", 22.5),
        ("计算：-1.25（四舍五入保留1位小数）", -1.3),
        ("求12、15、9、14、10、13、17的算术平均数，四舍五入保留2位小数。", 12.86),
    ],
)
def test_independent_exact_numeric_solution(prompt, value):
    assert solve(prompt, value) is None
    assert solve(prompt, value + 1) == "variant_math_incorrect"


@pytest.mark.parametrize(
    ("prompt", "value"),
    [
        ("某公司七天送货单数量分别是 12、15、9、14、10、13、17。求这组数据的算术平均数。", 13.7),
        ("求12、15、9、14、10、13、17的算术平均数。", 13.7),
        ("求18、16、20、14、22、10的平均数。", 16.6666666667),
        ("求8.5、9、7.5、10、8、9.5、7、8.5、9的平均数。", 8.5555555556),
        ("计算：2²+3", 25),
        ("计算：2²+3", 7),
        ("计算：2₃+1", 24),
        ("计算：①2+3", 15),
        ("求 4² 的 1/2 是多少？", 21),
        ("计算：1÷0", 1),
        ("计算：__import__('os')", 4),
        ("计算：1**200", 1),
        ("计算：2+" * 200, 1),
        ("计算：2+3，之后减4", 5),
        ("计算：1 2+4", 16),
        ("长方形长10米，宽8厘米，周长是多少米？", 36),
    ],
)
def test_ambiguous_or_unsupported_forms_cannot_be_accepted(prompt, value):
    assert solve(prompt, value) == "variant_math_unverified"


def test_rule_cannot_mask_incorrect_question_or_wrong_objective():
    assert solve("计算：1+2", 3, tolerance=1000) == "variant_math_unverified"
    assert solve("计算：4×7", 28, topic="有理数加减") == "variant_target_mismatch"
    assert solve("计算：4+7", 11, topic="匀速运动") == "variant_target_mismatch"
