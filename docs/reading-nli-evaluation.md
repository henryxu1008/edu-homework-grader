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

仅在隔离的验收环境中，给 Grader 进程指定 `READING_NLI_MODEL_DIRECTORY` 指向上述 deberta 子目录，并给 Core API 进程设置 `READING_ASSIST_ENABLED=true`。两个进程都要重启。Grader 启动时校验固定版本的权重、分词器、配置文件摘要，只读取本地模型。每个进程同时仅处理一次辅助请求。关闭时清除两个验收进程的环境变量并重启。常规判卷、健康检查和学生试做不依赖辅助模型。

1. 任课教师在未完成的 E4 第 3 版任务点击分析。客户端向 `POST /v1/review-tasks/{id}/reading-assistance` 仅提交当前任务版本。服务器以判卷时的答案和评分规则快照为准，先后两次核验教师权限、学生数据处理限制和任务状态。
2. Core 只向允许的内部 Grader 发送规则和作答文本，拦截已知身份字段及可识别的联系方式模式。模型使用作答与评分证据，不会收到学生档案、题号、预期得分或整篇材料。文本过滤不能保证识别所有身份信息。
3. 沿用上一轮候选判读，另外核对主体、否定、数量、单位、关系方向、角色互换及近似照抄时的关键替换。方向按最相近的完整证据核对，避免把含义相同而语序相反的两条参考表达拆成可随意组合的词。词面检查仍可能漏掉复杂指代或拦住正确改写。
4. 任一点存在风险或证据不足，返回空的总分建议和逐点核对理由。没有建议不等于得零分。建议不会写入成绩、代填复核理由、创建决定或更新掌握度。版本冲突需刷新。模型缺失、繁忙或异常时仍可人工复核。

复现三组配对比较可运行以下命令，只需 deberta 子目录。每份作答复用完全相同的候选结果，`assistance.suggested_score` 保存可空的总分建议。为计算可比指标，空建议在 `scores.assisted` 中回退到原始 E4 暂分。应同时报告回退数量和相对原暂分新增的误给分数。

```sh
python services/grader/scripts/evaluate_reading_nli.py cases.json /weights comparison.json --teacher
```

双主体新题入库的归属验证另有边界。单句同时包含两个人名、一个事实和施事与受事关系时，现有评分规则不足以确定问题究竟在问哪一方。此类题会被保守拦截，建议按对象分别陈述事实。
