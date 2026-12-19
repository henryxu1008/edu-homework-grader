# 英语阅读语义评分离线评测

这项实验只用合成题。运行入口为 `services/grader/scripts/evaluate_reading_nli.py`，正式判卷和学生试做均不使用 NLI。教师复核可独立启用只读辅助，默认关闭。第 2、3 版阅读评分规则按已发布版本执行。

## 实验设计

在相同作答上分别运行 E4 第 3 版、仅分离因果从句、分句加 MiniLM、分句加 DeBERTa。只在评分点原判断为证据不足时尝试补判。缺失主体、主体歧义、明确错配以及不满足否定、数量或方向约束的候选不能通过模型补判。因果分句处理只用于单点题，避免把结果里的数量和否定带到原因中。模型收到的是作答事实和候选证据，不含正确分数。

两种模型都使用向量相似度不低于 0.50、蕴含概率不低于 0.95 的门槛。教师辅助复用这两个候选门槛。模型高置信度仍可能出错，特别是原文和答案只差一个细节时。所有结果保留教师复核。该实验只尝试补分，无法消除现有规则已经给出的错分。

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

## 教师复核辅助

如需对照原文和学生作答逐项复核，请参阅[本地语义复核与合成盲测](reading-semantic-review.md)。

### 隔离环境安装

`reading-evidence-v2` 需要已安装的 Grader 开发环境、本地 DeBERTa 和固定的英文句法管线。可在隔离的 Python 3.13 环境、仓库根目录执行以下命令。英文模型来自 [spaCy 官方模型发布页](https://github.com/explosion/spacy-models/releases/tag/en_core_web_sm-3.8.0)。

```sh
python -m pip install "services/grader[reading-context]"
python -m pip install --no-deps "https://github.com/explosion/spacy-models/releases/download/en_core_web_sm-3.8.0/en_core_web_sm-3.8.0-py3-none-any.whl#sha256=1932429db727d4bff3deed6b34cfc05df17794f4a52eeb26cf8928f7c1a0fb85"
python -m pytest services/grader/tests/test_contextual_reading.py services/grader/tests/test_reading_assistance.py
```

仅在隔离验收时设置 Grader 进程的 `READING_NLI_MODEL_DIRECTORY` 指向上述 deberta 子目录，并设置 Core API 进程的 `READING_ASSIST_ENABLED=true`。重启两个进程。Grader 启动时校验 NLI 权重、分词器及配置摘要，检查 spaCy 3.8.21 和 en_core_web_sm 3.8.0 的包版本，只读取本地模型。每个进程同时仅处理一次辅助请求。关闭时清除两个验收进程的环境变量并重启。生产安装不包含可选句法依赖。常规判卷、健康检查和学生试做均不依赖辅助模型。缺失模型、繁忙或异常时仍可人工复核。

### 从题干回到原文

1. 任课教师在未完成的 E4 第 3 版任务点击分析，客户端向 `POST /v1/review-tasks/{id}/reading-assistance` 仅提交当前任务版本。Core 在推理前后核对权限、学生数据处理限制、全部引用来源的 AI 处理许可与有效期、任务状态和内容版本。
2. Core 只向允许的内部 Grader 发送协议版本、已发布题干及阅读材料、判卷时的规则和作答快照。拦截已知身份字段及联系方式模式，文本过滤无法识别所有身份信息。学生档案、题号、预期得分均不发送。DeBERTa 继续核对候选短语与作答，句法管线在本地处理题干、原文和作答。
3. 每个评分点记录问题焦点和证据所在句，并尽量定位主体、动作、对象、时间、条件及原因。按完整单词匹配，忽略大小写与空白差异。原文证据无法唯一定位时提示核对来源。检查题干限定、角色互换、时序和归属等风险，保留旧版全部风险。复杂指代、跨句推理和自由改写仍可能漏报或误报。
4. Grader 只返回协议定义的证据位置、风险与核对理由。位置使用原始材料的 Unicode 码点下标，左闭右开。Core 核验评分点、证据唯一性和片段范围，从自己的原文中截取展示文本。异常响应不展示。无风险提示也必须由教师判断。辅助结果不含得分或置信度，不能写入成绩、代填理由、创建复核决定或更新掌握度。

对比新旧证据时，同一份作答分别运行旧版 `assist_reading` 与 `POST /v1/assist/reading`。对预期零分的样本，只要有一个评分点未提示风险，即记为一次漏报。对正确答案，所有评分点均未提示风险才算保留。分开报告关系错误、标准答案、自由改写与部分正确作答。这些指标只衡量教师核对提示，不能等同于评分准确率。

### 历史基线

下列 `--teacher` 命令复现旧版短语辅助的三组离线比较，不调用联合验证接口。仅需 deberta 子目录。每份作答复用相同候选结果。只有离线脚本计算假设分数 `hypothetical_score`。所有评分点看似吻合时假设给满分，其余作答在 `scores.assisted` 中回退到原始 E4 暂分。应同时报告回退数量和相对原暂分新增的误给分数。

```sh
python services/grader/scripts/evaluate_reading_nli.py cases.json /weights comparison.json --teacher
```

双主体新题入库的归属验证另有边界。单句同时包含两个人名、一个事实和施事与受事关系时，现有评分规则不足以确定问题究竟在问哪一方。此类题会被保守拦截，建议按对象分别陈述事实。

## 第二轮封存盲测和产品决策

评测代码为 `8926689`。24 道新合成题共 184 份作答，输入 SHA-256 为 `0ef0be0a1bf4ffe324166819b98bced93416405792b873dff044dcb3e591086e`。目标是分数完全一致率至少 90%，且相对 E4 不新增误给分。以下为离线比较，未由真实教师双评。

| 方案 | 完全一致 | 多给 | 少给 | 自由改写命中 |
| --- | --- | --- | --- | --- |
| E4 第 3 版暂分 | 154/184 | 6 | 24 | 0/24 |
| 上轮 DeBERTa 补判 | 161/184 | 13 | 10 | 14/24 |
| 增加事实检查，存疑回退 | 164/184 | 9 | 11 | 13/24 |

第三组 138 份回退，46 份产生满分候选，其中 9 份与预期不符。与原暂分相比，纠正了 13 份漏判，新增 3 份误给。两项目标都没有达到。9 份多给中有 8 份属于关系错误。即使动作和宾语完全吻合，作答也可能将事件的先后次序写反。仅依靠证据短语无法验证题干要求的时间关系。

因此，教师界面只展示待核对的短语及风险。正式判卷仍执行已发布的 E4 版本。需要区分既有的系统暂分与复核辅助证据。禁止把上表中的离线假设分数解释成上线后的成绩或教师决策质量。
