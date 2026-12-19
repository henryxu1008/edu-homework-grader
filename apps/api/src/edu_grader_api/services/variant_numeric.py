"""Independent numeric checks for newly generated practice, never student input."""

import ast
import operator
import re
from fractions import Fraction

# Only closed, bounded problem forms are eligible. No dynamic execution, no
# extraction of the last equation in the explanation as an answer oracle.
# Fold only full-width ASCII. Compatibility normalization changes exponents,
# subscripts and circled numbers into adjacent decimal digits (2² -> 22).
_FULLWIDTH_ASCII = str.maketrans({code: code - 0xFEE0 for code in range(0xFF01, 0xFF5F)})
_VALUE = r"[0-9]{1,7}(?:\.[0-9]{1,5})?"
_NUMBER = rf"(-?{_VALUE})"
_POSITIVE = rf"({_VALUE})"
_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
}
_UNITS = r"米|厘米|千米|分米|毫米"
_UNKNOWN = "variant_math_unverified"
_WRONG = "variant_math_incorrect"


def _arithmetic(expression: str) -> Fraction:
    expression = expression.translate(str.maketrans("×÷−", "*/-"))
    if (
        len(expression) > 160
        or not re.fullmatch(r"[0-9.()+*/-]+", expression)
        or re.search(r"//|\*\*|[0-9]{8}", expression)
    ):
        raise ValueError
    tree = ast.parse(expression, mode="eval")
    if sum(1 for _ in ast.walk(tree)) > 60:
        raise ValueError

    def value(node: ast.expr) -> Fraction:
        if isinstance(node, ast.Constant):
            text = ast.get_source_segment(expression, node)
            if text and re.fullmatch(_VALUE, text):
                return Fraction(text)
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
            return -value(node.operand) if isinstance(node.op, ast.USub) else value(node.operand)
        if isinstance(node, ast.BinOp) and type(node.op) in _OPS:
            return _OPS[type(node.op)](value(node.left), value(node.right))
        raise ValueError

    return value(tree.body)


def _solve(text: str, *, rounding: bool) -> tuple[str, Fraction]:
    """Return the operation actually asked for and its exact result."""
    if re.search(r"[0-9]\s+[0-9]", text):
        raise ValueError
    text = re.sub(r"\s+", "", text.replace("−", "-")).rstrip("。?！!.")
    if m := re.fullmatch(
        r"(?:计算|求值|Calculate|Evaluate|Whatis):?([0-9.()+×÷*/-]+)=?", text, re.I
    ):
        if not rounding and not re.search(r"[0-9)](?:[+×÷*/-])", m[1]):
            raise ValueError
        return "arithmetic", _arithmetic(m[1])
    if m := re.fullmatch(
        rf"(?:[\u4e00-\u9fff]{{1,15}}(?:的)?数据(?:为|是)|数据|求|计算|求下列数据的平均数|[\u4e00-\u9fff]{{1,22}}分别是):?"
        rf"({_NUMBER}(?:[,、]{_NUMBER}){{1,19}})(?:[,。]?(?:求|计算)?(?:这组数据的|的)?(?:算术)?平均数(?:是多少)?)?",
        text,
    ):
        # A list of numbers by itself is not a question.
        if "平均数" not in text or any(
            w in text for w in ("加权", "去掉", "不计", "去除", "除去", "剔除")
        ):
            raise ValueError
        values = [Fraction(v) for v in re.split("[,、]", m[1])]
        return "mean", sum(values, Fraction()) / len(values)
    if m := re.fullmatch(
        rf"(?:求|计算)?{_POSITIVE}的([0-9]{{1,6}})/([0-9]{{1,6}})(?:是|等于)?多少", text
    ):
        return "fraction", Fraction(m[1]) * Fraction(int(m[2]), int(m[3]))
    if m := re.fullmatch(
        rf"[\u4e00-\u9fff]{{1,12}}原价{_POSITIVE}元,(?:现在|商店)?(?:按|打){_POSITIVE}折"
        r"(?:出售)?,(?:现价|折后价|实际要付)(?:是|为)?多少元",
        text,
    ):
        price, discount = map(Fraction, m.groups())
        if price <= 0 or not 0 < discount <= 10:
            raise ValueError
        return "discount", price * discount / 10
    if m := re.fullmatch(
        rf"(?:一个|一块|一张)?长方形[\u4e00-\u9fff]{{0,6}}长{_POSITIVE}({_UNITS})[,、]宽"
        rf"{_POSITIVE}\2,(?:求|计算)?(?:这个长方形的|它的)?周长(?:是|为)?(?:多少)?(?:\2)?",
        text,
    ):
        length, width = Fraction(m[1]), Fraction(m[3])
        if not 0 < width <= length:
            raise ValueError
        return "perimeter", 2 * (length + width)
    if m := re.fullmatch(
        rf"[\u4e00-\u9fff]{{1,12}}匀速行驶{_POSITIVE}小时,(?:共|一共)?(?:行驶|行|走)(?:了)?"
        rf"{_POSITIVE}千米,(?:它的|平均)?速度(?:是|为)?多少千米(?:每小时|/小时)",
        text,
    ):
        hours, distance = map(Fraction, m.groups())
        return "motion", distance / hours
    if m := re.fullmatch(
        rf"[\u4e00-\u9fff]{{1,12}}(?:以)?每小时(?:行驶|行|走)?{_POSITIVE}千米(?:的速度)?"
        rf"[,，]?匀速行驶{_POSITIVE}小时,(?:一共|共)?(?:行驶|行|走)(?:了)?多少千米",
        text,
    ):
        speed, hours = map(Fraction, m.groups())
        return "motion", speed * hours
    raise ValueError


_TOPIC_FORMS = {
    "算术平均数": "mean",
    "匀速运动": "motion",
    "百分数折扣": "discount",
    "长方形周长": "perimeter",
    "求一个数的几分之几": "fraction",
    "有理数加减": "arithmetic",
}


def verify_numeric(candidate: dict) -> str | None:
    """Never equate the model's answer with an independent solution."""
    prompt = candidate.get("prompt")
    if not isinstance(prompt, str) or not 0 < len(prompt) <= 512:
        return _UNKNOWN
    text = prompt.translate(_FULLWIDTH_ASCII).strip()
    places = None
    rounding = re.search(r"[,(。]?(?:结果)?四舍五入保留([0-5])位小数\)?[。?]?$", text)
    if rounding:
        places = int(rounding[1])
        text = text[: rounding.start()]
    try:
        mode, solution = _solve(text, rounding=places is not None)
        topic = candidate.get("knowledge_point")
        if _TOPIC_FORMS.get(topic, mode) != mode:
            return "variant_target_mismatch"
        if topic == "有理数加减" and re.search(r"[×÷*/]", text):
            return "variant_target_mismatch"
        if places is not None:
            scale = 10**places
            magnitude = (abs(solution) * scale + Fraction(1, 2)) // 1
            solution = Fraction(-magnitude if solution < 0 else magnitude, scale)
        denominator = solution.denominator
        for factor in (2, 5):
            while denominator % factor == 0:
                denominator //= factor
        if denominator != 1:
            # A recurring decimal needs a stated rounding rule.
            return _UNKNOWN
        rule = candidate["rule_json"]
        expected = rule["expected"]
        if type(expected) not in (int, float) or rule.get("tolerance", 0) != 0:
            return _UNKNOWN
        if solution != Fraction(str(expected)):
            return _WRONG
    except (ArithmeticError, KeyError, TypeError, SyntaxError, ValueError):
        return _UNKNOWN
    return None
