# 英语阅读语义评分离线评测

这项实验只用合成题。运行入口为 `services/grader/scripts/evaluate_reading_nli.py`，HTTP 判卷服务和学生试做均未启用 NLI。第 2、3 版阅读评分规则按已发布版本执行。

## 实验设计

在相同作答上分别运行 E4 第 3 版、仅分离因果从句、分句加 MiniLM、分句加 DeBERTa。只在评分点原判断为证据不足时尝试补判。缺失主体、主体歧义、明确错配以及不满足否定、数量或方向约束的候选不能通过模型补判。因果分句处理只用于单点题，避免把结果里的数量和否定带到原因中。模型收到的是作答事实和候选证据，不含正确分数。

两种模型都使用向量相似度不低于 0.50、蕴含概率不低于 0.95 的门槛。阈值只用于这次比较。模型高置信度仍可能出错，特别是原文和答案只差一个细节时。所有结果保留教师复核。该实验只尝试补分，无法消除现有规则已经给出的错分。

## 准备

使用现有 Grader 开发环境与仓库固定的英语向量模型。使用已配置的 `ENGLISH_EMBEDDING_MODEL_DIRECTORY`、`ENGLISH_EMBEDDING_MODEL_ID`、`ENGLISH_EMBEDDING_MODEL_REVISION` 和 `ENGLISH_EMBEDDING_MODEL_DIGEST`。额外的两个公开快照只需保存在工作目录之外。

| 本地子目录 | 模型及固定版本 |
| --- | --- |
| mini | [cross-encoder/nli-MiniLM2-L6-H768](https://huggingface.co/cross-encoder/nli-MiniLM2-L6-H768/tree/b95119ce93d3e065de6214e38cd4a97b0f2f2c6d) |
| deberta | [cross-encoder/nli-deberta-v3-small](https://huggingface.co/cross-encoder/nli-deberta-v3-small/tree/fa2804872c3b4bd748f38c0185cc85775361e735) |

每个子目录需包含对应版本的 `model.safetensors`、配置与分词器文件。脚本校验权重 SHA-256，只从本地读取，禁用自定义模型代码。无需 OpenAI 密钥或远程推理服务。在禁网容器中将权重和输入只读挂载，并将 `services/grader/src` 加入 Python 导入路径。

## 输入与执行

输入是 UTF-8 JSON 数组。每题使用唯一题号，单点的 subject 为空，双点题的两个 subject 不同。每个得分点提供一条原文证据与一至两种同义表达。以下合成数据可用于检查脚本是否正常。

```json
[
  {
    "id": "demo",
    "facts": [
      {"subject": "", "answer": "the road was flooded", "alternatives": ["the road was under water"]}
    ],
    "responses": [
      {"kind": "standard", "text": "The bus could not pass because the road was flooded.", "score": 1},
      {"kind": "negation", "text": "The road was not flooded.", "score": 0}
    ]
  }
]
```

```sh
python services/grader/scripts/evaluate_reading_nli.py cases.json /weights comparison.json
```

结果包含输入摘要、权重版本、每份作答各项得分及逐点依据，不复制答案文本。若出现模型缺失、推理不可用或截断风险，脚本终止评测，避免把依赖失败当成答错。用不同文件保存开发集和新盲集，分别报告预期分数完全一致率、零分误给、满分漏给及半分偏差。新盲集开封前固定代码、模型、阈值和题集摘要。

## 首轮离线结论

提前封存的 20 道合成题包含 128 份作答。开发阶段使用另 248 份作答，新盲测未用来调阈值。初答与预期由 AI 构造，教师尚未双评。

| 方案 | 分数完全一致 | 自由改写命中 | 近似错答误给分 |
| --- | --- | --- | --- |
| 现有 E4 第 3 版 | 107/128 | 0/20 | 0/20 |
| 仅因果分句 | 107/128 | 0/20 | 0/20 |
| 分句加 MiniLM | 117/128 | 10/20 | 1/20 |
| 分句加 DeBERTa | 120/128 | 14/20 | 2/20 |

两个模型都保留了否定、互换事实和部分作答样例的原有得分。DeBERTa 纠正了 15 份漏判，也给两份错误回答打了满分。一个错误将桥的承重梁换成扶手，另一个将声音超前换成落后。前一种错误两个模型都出现了，即使两者同意也不足以作为给分依据。

现阶段仅建议评估模型辅助教师定位可能漏给分的答案。后续应单独核实核心实体、数量和关系方向，使用独立新题复验，避免调整同批盲测结果。
