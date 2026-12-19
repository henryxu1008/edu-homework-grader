"""Shared, bounded problem shapes. Answers are always computed from the final prompt."""

from dataclasses import dataclass
from difflib import SequenceMatcher
import re


@dataclass(frozen=True)
class NumericForm:
    operation: str
    example: str


# Each family is ordered from one-step to more demanding situations. An extra
# option lets a five-question set avoid the closest match to the source.
FORMS = {
    "有理数加减": (
        NumericForm(
            "rise", "清晨气温为-6摄氏度，随后升高9摄氏度，现在气温是多少摄氏度？"
        ),
        NumericForm("fall", "潜水员的海拔为-5米，又下潜8米，现在的海拔是多少米？"),
        NumericForm("change", "冷库温度从-12摄氏度升至-3摄氏度，升高了多少摄氏度？"),
        NumericForm(
            "moves",
            "在数轴上从-8出发，先向右移动13个单位，再向左移动6个单位，终点表示的数是多少？",
        ),
        NumericForm(
            "recover", "竞赛中先扣7分，再加12分，最终得分为3分，初始得分是多少分？"
        ),
        NumericForm(
            "journey",
            "以向东为正方向，小舟从坐标-3米处向西航行8米，再向东航行6米，最终坐标是多少米？",
        ),
    ),
    "求一个数的几分之几": (
        NumericForm("part", "图书角有48本书，其中3/8是科普书，科普书有多少本？"),
        NumericForm("part", "一根长36米的绳子，用去全长的2/3，用去了多少米？"),
        NumericForm("part", "合唱团共有45人，男生占总人数的2/5，男生有多少人？"),
        NumericForm("part", "水箱可装80升水，现有水量是容量的7/10，水箱里有多少升水？"),
        NumericForm(
            "part", "一条步道全长84千米，已铺好全程的5/12，铺好的路段有多少千米？"
        ),
        NumericForm(
            "part",
            "仓库储存了144千克大米，拨出库存的7/16作为救援物资，拨出了多少千克大米？",
        ),
    ),
    "百分数折扣": (
        NumericForm("discount", "球拍标价80元，打9折后售价多少元？"),
        NumericForm("percent", "参观券原价50元，学生按原价的80%购票，每张实付多少元？"),
        NumericForm("discount", "书店将定价120元的画册按7.5折出售，买一本需要多少元？"),
        NumericForm(
            "reduction", "一副耳机售价240元，活动期间降价15%，活动价是多少元？"
        ),
        NumericForm("discount_qty", "每张车票原价30元，团购打8折，买4张共需多少元？"),
        NumericForm(
            "double_discount",
            "一辆自行车原价800元，先打9折，再按折后价打8折，最终售价多少元？",
        ),
    ),
    "算术平均数": (
        NumericForm("mean", "小林三次跳远的成绩为3、4、5米，平均每次跳多少米？"),
        NumericForm(
            "mean", "气象站四次测得的气温为-3、1、4、6摄氏度，平均气温是多少摄氏度？"
        ),
        NumericForm(
            "mean", "五个小组分别回收了8、6、9、12、10千克废纸，平均每组回收多少千克？"
        ),
        NumericForm(
            "mean", "机器人四次完成任务分别用时10、12、13、15秒，平均用时多少秒？"
        ),
        NumericForm(
            "mean",
            "果园连续六天采摘量分别为18、22、19、21、24、16千克，日均采摘量是多少千克？",
        ),
        NumericForm(
            "mean",
            "运动员五轮投掷的距离为12.1、12.3、12.5、12.7、12.9米，平均距离是多少米？",
        ),
    ),
    "匀速运动": (
        NumericForm(
            "distance", "列车以每小时80千米的速度匀速行驶3小时，行驶了多少千米？"
        ),
        NumericForm("speed", "轮船匀速航行4小时走了96千米，每小时航行多少千米？"),
        NumericForm(
            "time", "自行车匀速骑行全程45千米，速度为每小时15千米，需要多少小时？"
        ),
        NumericForm("distance", "传送带每秒匀速移动2米，经过45秒，物品移动了多少米？"),
        NumericForm(
            "remaining",
            "全程240千米，客车以每小时60千米的速度匀速行驶了2小时，还剩多少千米？",
        ),
        NumericForm(
            "proportional",
            "无人机匀速飞行6分钟经过900米，保持相同速度飞行10分钟能飞多少米？",
        ),
    ),
    "长方形周长": (
        NumericForm(
            "perimeter", "长方形相框长30厘米，宽20厘米，沿边框一周需要多少厘米装饰条？"
        ),
        NumericForm(
            "perimeter", "操场是长80米、宽50米的长方形，沿边线跑一圈是多少米？"
        ),
        NumericForm("width", "长方形卡片周长36厘米，长12厘米，宽是多少厘米？"),
        NumericForm(
            "length", "菜园呈长方形，围一圈的篱笆长60米，宽10米，菜园长多少米？"
        ),
        NumericForm(
            "difference", "长方形展板长90厘米，宽比长短30厘米，周长是多少厘米？"
        ),
        NumericForm(
            "ratio", "长方形花坛宽8米，长是宽的3倍，给花坛围一圈需要多少米围栏？"
        ),
    ),
}
_NUMBER = re.compile(r"-?[0-9]+(?:\.[0-9]+)?")
FULLWIDTH_ASCII = str.maketrans({code: code - 0xFEE0 for code in range(0xFF01, 0xFF5F)})


def compact(text: str) -> str:
    return re.sub(r"\s+", "", text.translate(FULLWIDTH_ASCII).replace("−", "-")).rstrip(
        "。?！!."
    )


def _pattern(example: str) -> re.Pattern[str]:
    # Literals and quantities alternate. Match complete statements only.
    return re.compile(
        r"(-?[0-9]{1,7}(?:\.[0-9]{1,5})?)".join(
            re.escape(part) for part in _NUMBER.split(compact(example))
        )
    )


# For larger batches rotate the situation before repeating a calculation.
# Only these noun substitutions preserve the units and meaning of each frame.
_CONTEXTS = (
    "清晨 夜间 上午 雨后",
    "潜水员 潜水艇 水下机器人 探测器",
    "冷库 冰柜 冷藏室 实验室",
    "在数轴上 在水平数轴上 在一条数轴上 在一条水平数轴上",
    "竞赛 答题赛 闯关游戏 知识竞赛",
    "小舟 帆船 快艇 皮划艇",
    "图书角 校图书馆 社区书屋 阅览室",
    "绳子 彩带 丝带 细绳",
    "合唱团 乐队 舞蹈队 读书社",
    "水箱 水桶 储水罐 鱼缸",
    "步道 公路 跑道 自行车道",
    "仓库 粮站 粮库 食堂",
    "球拍 背包 头盔 足球",
    "参观券 入场券 电影票 展览门票",
    "画册 词典 地图册 科普读物",
    "耳机 手套 眼镜 护膝",
    "车票 船票 影票 滑雪票",
    "自行车 童车 电动自行车 山地车",
    "小林 小夏 小周 小方",
    "气象站 考察队 观测站 研究员",
    "废纸 旧报纸 纸箱 纸板",
    "机器人 无人车 机械臂 探测车",
    "果园 茶园 菜园 农场",
    "运动员 参赛选手 小明 小雨",
    "列车 客车 货车 汽车",
    "轮船 游船 渡轮 货船",
    "自行车 山地车 公路车 单车",
    "传送带 输送带 传送装置 运输带",
    "客车 大巴 运输车 货车",
    "无人机 模型飞机 热气球 飞艇",
    "相框 画框 镜框 窗框",
    "操场 球场 运动场 训练场",
    "卡片 明信片 书签 照片",
    "菜园 果园 苗圃 农田",
    "展板 黑板 木板 画布",
    "花坛 花圃 草坪 绿地",
)


def _scenarios(example: str) -> tuple[str, ...]:
    for group in _CONTEXTS:
        source, *alternatives = group.split()
        if source in example:
            return (example, *(example.replace(source, word) for word in alternatives))
    return (example,)


_EXAMPLES = {
    form: _scenarios(form.example) for choices in FORMS.values() for form in choices
}
_PATTERNS = tuple(
    (topic, form.operation, _pattern(example))
    for topic, choices in FORMS.items()
    for form in choices
    for example in _EXAMPLES[form]
)


def numeric_shape(text: str) -> tuple[str, str, tuple[str, ...]] | None:
    for topic, operation, pattern in _PATTERNS:
        if match := pattern.fullmatch(text):
            return topic, operation, match.groups()
    return None


def numeric_prompt_format(topic: str | None, bands: list[str], avoid: list[str]) -> str:
    choices = list(FORMS.get(topic or "", ()))
    if not choices:
        return (
            "Use a closed arithmetic expression, e.g. Calculate: (18+6)/3 or 计算：8×7-6。"
            "Use small numbers, + - × ÷ and parentheses only. No answers in the prompt."
        )
    # Keep source text in the data field only. Rank the examples locally.
    references = [_NUMBER.sub("#", compact(x)) for x in avoid]

    def overlap(example: str) -> float:
        shape = _NUMBER.sub("#", compact(example))
        return max(
            (
                SequenceMatcher(None, ref, shape, autojunk=False).ratio()
                for ref in references
            ),
            default=0.0,
        )

    # Drop the closest structure and prefer unused contexts for the remaining
    # positions. Neither operation reads a learner's profile or model answer.
    if references and len(bands) < len(choices):
        choices.remove(max(choices, key=lambda form: overlap(form.example)))
    batches = {form: sorted(_EXAMPLES[form], key=overlap) for form in choices}
    ranks = {"foundation": 0, "standard": 1, "stretch": 2}
    order = sorted(range(len(bands)), key=lambda i: ranks[bands[i]])
    prompts = [""] * len(bands)
    last = -1
    for pos, index in enumerate(order):
        target = ranks[bands[index]] * (len(choices) - 1) // 2
        if len(bands) >= len(choices):
            slot = pos % len(choices)
        else:
            slot = min(max(target, pos), len(choices) - len(bands) + pos)
            slot = max(last + 1, slot)
        last = slot
        examples = batches[choices[slot]]
        offset = pos // len(choices)
        prompts[index] = f"{index + 1}. {examples[offset % len(examples)]}"
    limits = {
        "求一个数的几分之几": "分子、分母、总量均为正整数，分子小于分母，总数能被分母整除。",
        "百分数折扣": "折数在0到10之间，百分比在0到100之间，数量为整数，实付最多两位小数。",
        "算术平均数": "每组数据项数不变，除气温外用正数，均值必须能除尽。",
        "长方形周长": "长大于宽，长度均为正，条件须合理。",
        "匀速运动": "时间速度路程均为正，剩余路程为正。",
    }
    return (
        "题干按序号逐条采用下列句式，仅更换数值，不改文字、单位或数据项数，不输出序号。"
        "使用阿拉伯数字，遵守题意，保证量值合理。不同题须改变数值组合，不照抄原题。"
        + limits.get(topic or "", "")
        + "\n"
        + "\n".join(prompts)
    )
