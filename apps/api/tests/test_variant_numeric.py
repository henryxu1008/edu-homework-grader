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


@pytest.mark.parametrize(
    "topic,expected",
    [
        ("有理数加减", [3, -13, 9, -1, -2, -5]),
        ("求一个数的几分之几", [18, 24, 18, 56, 35, 63]),
        ("百分数折扣", [72, 40, 90, 204, 96, 576]),
        ("算术平均数", [4, 2, 9, 12.5, 20, 12.5]),
        ("匀速运动", [240, 24, 3, 90, 120, 1500]),
        ("长方形周长", [100, 260, 6, 20, 300, 64]),
    ],
)
def test_each_generated_form_is_solved_independently(topic, expected):
    from edu_generator.numeric_forms import FORMS, _EXAMPLES

    for form, answer in zip(FORMS[topic], expected, strict=True):
        assert len(set(_EXAMPLES[form])) == 4
        for example in _EXAMPLES[form]:
            assert solve(example, answer, topic=topic) is None, example
        assert solve(form.example, answer + 1, topic=topic) == "variant_math_incorrect"
        assert (
            solve(form.example, answer, topic="算术平均数" if topic != "算术平均数" else "匀速运动")
            == "variant_target_mismatch"
        )


@pytest.mark.parametrize(
    "prompt,answer",
    [
        ("摩托车每小时行驶84千米，匀速行驶四分之三小时，共行驶多少千米？", 63),
        ("快艇匀速行驶五分之二小时，共行驶16千米，速度是多少千米每小时？", 40),
        ("机器人四次完成任务分别用时9、11、12、16秒，平均用时多少秒？", 12),
        ("长方形卡片周长42厘米，长13厘米，宽是多少厘米？", 8),
        ("列车以每小时９６千米的速度匀速行驶１.５小时，行驶了多少千米？", 144),
    ],
)
def test_new_quantities_and_fractional_time(prompt, answer):
    assert solve(prompt, answer) is None
    assert solve(prompt, answer + 1) == "variant_math_incorrect"


@pytest.mark.parametrize(
    "prompt",
    [
        "快艇匀速行驶三分之五小时，共行驶16千米，速度是多少千米每小时？",
        "长方形卡片周长40厘米，长7厘米，宽是多少厘米？",
        "长方形展板长15厘米，宽比长短30厘米，周长是多少厘米？",
        "球拍标价80元，打12折后售价多少元？",
        "图书角有48本书，其中1/0是科普书，科普书有多少本？",
        "全程100千米，客车以每小时60千米的速度匀速行驶了2小时，还剩多少千米？",
        "每张车票原价30元，团购打8折，买4.5张共需多少元？",
        "冷库温度从-3摄氏度升至-12摄氏度，升高了多少摄氏度？",
        "果园连续六天采摘量分别为-18、22、19、21、24、16千克，日均采摘量是多少千克？",
        "潜水员的海拔为-5米，又下潜-8米，现在的海拔是多少米？",
        "潜水员的海拔为-5米，又下潜8米，现在的海拔是多少米？随后上浮2米。",
        "球拍标价8²元，打9折后售价多少元？",
    ],
)
def test_nonsensical_or_modified_context_is_not_approved(prompt):
    assert solve(prompt, 0) == "variant_math_unverified"
