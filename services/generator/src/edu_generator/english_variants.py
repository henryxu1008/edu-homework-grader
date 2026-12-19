"""Bounded, server-owned schema hints for English classroom variants."""

import re
import unicodedata


# Context and syntax are independent of the requested item difficulty and skill.
_CONTEXTS = (
    "园艺 观星 陶艺 球赛 航海 剧场 邮局 集市 摄影 博物馆 "
    "野餐 合唱 修车 车站 拼图 护林 烘焙 泳池 救援 校报"
).split()
_FRAMES = {
    "E1": ("主语开头", "状语前置", "并列句", "名词带修饰语", "从句引入"),
    "E4": ("直接提问", "背景前置", "限定对象", "情境从句", "动作短语引入"),
}

_E1 = (
    (
        r"\b(?:was|were)\b|(?:be\s*动词|系动词).*过去|过去.*be\s*动词|"
        r"\bbe\b.*\bpast\b|\bpast\b.*\bbe\b",
        "题面明确写 Choose was or were. 空后给 (be)，用单复数明确的主语及过去时间线索。"
        "允许重复 be，交替考查 was 和 were，避免集合名词和虚拟语气。",
    ),
    (
        r"third person singular|3rd person singular|simple present|present simple|一般现在|三单|第三人称单数",
        "题面明确写 Use the simple present. 用明确的第三人称单数主语和习惯性情境。"
        "不要仅靠 when、if 或时间短语暗示时态。",
    ),
    (
        r"simple past|past simple|past tense|irregular past|一般过去|过去式|过去时",
        "题面明确写 Use the simple past. 给动词原形，要求填写过去式，提供已结束的时间线索。"
        "若目标为不规则动词，避免原形和过去式相同的词。",
    ),
    (
        r"present participle|present continuous|present progressive|现在分词|现在进行",
        "题面明确要求填 -ing 形式。现在进行时题给出正确的 am、is 或 are，空格只填现在分词。",
    ),
    (
        r"plural|名词复数|不规则复数|复数名词",
        "给名词单数，用数量或谓语明确要求复数。按目标选择规则或不规则变化，避免单复数同形。",
    ),
    (
        r"comparative|比较级",
        "给形容词原级，明确比较两个对象和比较方向，避免两种比较级写法均可的词。",
    ),
)
_E4 = {
    "change": (
        r"change over time|changes over time|before and after|变化|变迁|前后对比",
        "只问同一对象同一属性在两个时点如何变化，题面要求同时回答前后状态，"
        "两时点各一个独立评分点，各0.5分。不能改问紧接着发生的事件。",
    ),
    "compare": (
        r"comparison|compare|contrast|difference|比较|差异|对比|异同",
        "只问两个不同对象在同一属性上的差异，要求同时回答两侧事实，"
        "每个对象一个独立评分点，各0.5分。",
    ),
    "sequence": (
        r"\b(?:sequence|precedes?|follows?)\b|顺序|先后",
        "只问指定动作紧邻的前一步或后一步。明确事件顺序，取相邻动作作证据，一个评分点1分。",
    ),
    "purpose": (
        r"purpose|goal|intention|目的|意图|意向",
        "只问行动者希望达成的目的，原文须明确写出预期结果。避免改问已发生的原因，一个评分点1分。",
    ),
    "cause": (
        r"\b(?:causes?|reasons?)\b|原因|起因|因果",
        "只问引发事件的已发生原因，用明确的因果关系作证据。避免改问愿望、目的或后果，一个评分点1分。",
    ),
    "location": (
        r"location|place detail|地点|位置",
        "只问指定动作发生的具体地点，原文只给一个匹配地点，以地点短语为证据，一个评分点1分。",
    ),
}


def _normalize_topic(knowledge_point: str | None) -> str:
    topic = unicodedata.normalize("NFKC", knowledge_point or "").casefold()
    return re.sub(r"[\W_]+", " ", topic).strip()


def reading_target(knowledge_point: str | None) -> str | None:
    topic = _normalize_topic(knowledge_point)
    return next(
        (key for key, (pattern, _) in _E4.items() if re.search(pattern, topic)), None
    )


def reading_point_count(knowledge_point: str | None) -> int | None:
    """Leave the number of points open for unrecognized curriculum targets."""
    target = reading_target(knowledge_point)
    if target is None:
        return None
    return 2 if target in {"change", "compare"} else 1


def english_prompt_format(kind: str, knowledge_point: str | None, count: int) -> str:
    """Describe how to vary the batch without echoing free-form curriculum text."""
    if kind not in _FRAMES or type(count) is not int or not 1 <= count <= 20:
        raise ValueError("Expected E1 or E4 and a batch size from 1 to 20")
    fallback = "依据课程目标和原题确定要考的能力及作答方向，题面给足线索，不改换考点。"
    if kind == "E1":
        guidance = (
            "英文题面不超过35词，明确唯一答案。词形题仅一个 ___ 空，紧跟括号原形，"
            "时态题必须在学生可见的题面写明时态。除目标限定词外同批不重复目标词。"
            "避免英美用法歧义，accepted_answers 收齐合理拼写。"
        )
        topic = _normalize_topic(knowledge_point)
        target = next(
            (hint for pattern, hint in _E1 if re.search(pattern, topic)), fallback
        )
    else:
        guidance = (
            "只写一个不超过25词的英文问题。阅读材料另写在 reading_material，三句共不超过65词。"
            "问题和原文的人物、事件须吻合。每个评分点用独立的连续原文短语作证据，"
            "不互相包含，不照抄题干线索。单点 subject 为空串，双点分别填不同对象或时段，"
            "如 Maya、round bowl、first half、before，须在原文和范答中连续出现。"
            "alternatives 只改写证据，不增减事实，证据和改写均不含任一主体。"
            "解析末行 Final answer: 写完整英文范答。双点分两句，用句号隔开，顺序不限，"
            "每句先写对应主体，再逐字写出证据。"
        )
        skill = reading_target(knowledge_point)
        target = _E4[skill][1] if skill else fallback
    if count == 1:
        return guidance + target + "与参考题更换情境和句式。"
    frames = _FRAMES[kind]
    plan = "、".join(
        f"{i + 1}{context}·{frames[i % len(frames)]}"
        for i, context in enumerate(_CONTEXTS[:count])
    )
    return (
        guidance
        + target
        + "按题号安排不同题材和句式，逐题换主角、事件及线索，不能只替换人名。"
        "与参考题雷同或不适合目标及难度时另换场景，保留考点。题面不输出编号或计划。"
        + plan
        + "。"
    )
