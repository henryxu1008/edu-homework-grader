# 阅读差值操作数的最小离线复核

基线为 [v12](reading-relations.md) 的 `12d2318`，合成标注先冻结在 `a795da1`，实现为 `466ca23`。本次只复核原先 101 个残余点中的两组，并附带检查原有 72 个互换对照。历史数据已经揭盲，只用于开发诊断。[公开回执](examples/operand-pilot-v1.json)包含统计、源代码哈希和合成结果。

**新增可复核候选为 0。** 原 2 个已有充分证据的候选不在这次的 52 点中，仍有 99 个点未解决。没有调整旧候选或生产分数。

后续的[跨句实体归属复核](reading-entity-paths.md)独立标注了这 17 篇原文的 34 条路径，单独衡量原文证据位置覆盖。评分口径保持不变。

## 独立复核发现

1. `scripts/relation_proof.py` 的 `_gap` 在读取原文前就按操作名返回。类型不一致优先停止，非测量类型也会停止。33 和 19 是首个拦截条件的计数。全部 101 点中有 22 个运算标签不一致，另 3 个更早因缺少主体被拦截。
2. `scripts/capture_event_pairs.py` 的旧六字段分别记录参与者、引文、运算、单位、基准和有符号值。这个格式可表达有符号值，却不能独立证明文本中的主语、方向词与比较对象分别在哪里、是否属于同一事件。保留六字段不变，互换句中的实体和方向，新核验能分辨等价陈述与矛盾陈述。这个反事实只验证独立查证的必要性。
3. `scripts/event_pairs.py` 和 `scripts/diagnose_relations.py` 还要求通过旧的数量、引文及原有语义门槛。只补差值解释最多可让 1 个点有机会通过。直接清除早期拦截无法证明其归属。

## 历史证据

共 34 份作答、17 篇原文。表内除前三行外各项可以重叠。判断主体与数量引文是否同句时，按词边界查找全部出现位置，忽略大小写，再核对冻结句法记录中的句子编号。这个方法无法排除别称、同义转述或代词。

| 检查 | 差值 33 点 | 运算不同 19 点 |
| --- | ---: | ---: |
| 原文中主体与引文同句 | 0 | 0 |
| 两者出现但分属不同句 | 28 | 14 |
| 原文中缺少字面主体或引文 | 5 | 5 |
| 学生作答中主体与引文同句 | 12 | 8 |
| 学生作答中找不到抽取的主体原词 | 21 | 10 |
| 左右数值相同，未判定角色和量纲 | 21 | 19 |
| 仅有数值符号相反 | 5 | 0 |
| 两侧相同且非空的基准在题干唯一出现 | 25 | 3 |
| 两侧引文均可精确唯一定位 | 33 | 16 |
| 完整作答引文的旧数量核验未能判定 | 29 | 19 |
| 通过旧独立数量门槛 | 1 | 0 |
| 原文 / 作答可提取局部差值 | 2 / 1 | 0 / 0 |
| 两侧均提取出局部差值 | 1 | 0 |
| 完成目标归属并新增候选 | 0 | 0 |

唯一两侧均提取成功的点仍缺少原文中的跨句实体连接。19 个运算分歧中有 11 个源侧标记为速率，无法从数值相等推断每单位的分母。最值得进一步独立标注的是原文中从题干主体到测量对象的中间连接及其引用范围。一次诊断无法把旧格式、抽取偏差和验证器覆盖不足的因果贡献分别量化。

互换对照中，原 v12 有 2 项明确矛盾、70 项不足。本原型单独运行时 72 项都保留复核，错误支持为 0，也没有检出那 2 个矛盾。不能用此局部实验替代原判定。

## 证据契约和边界

`reading-operands-v1` 由 `scripts/operand_evidence.py` 实现。文档 SHA-256、原始引用、所在句、主语、谓词、数量、方向词和基准均可回溯。字符范围采用原始文本的 Unicode 半开区间。方向和量值由两侧文本分别读取，重新绑定后才允许使用 v12 的精确差值比较器。角色调换必须同时改变符号。

仅支持明确的单句物理量差值、显式主语与显式基准。题干槽位用于检验两侧操作数，不能用于补写缺失操作数。历史样本要沿用旧数量和语义门槛。时态、词义轴、引文定位、单位或主体无法核对时保留复核。未展开跨句消解、速率或比率提取。

合成文本只用本机缓存的 spaCy 3.8.21、en_core_web_trf 3.8.0 和 pyBART 2.2.6 在断网容器生成句法快照。方向沿用已有相反关系和 [WordNet 3.0](../scripts/tests/fixtures/WordNet-LICENSE.txt) 的形容词反义关系。对项目 `_DIMENSION_NAMES` 中的每个形容词，使用 NLTK 3.10.4 按词义顺序取首个有反义词的同名词元，存放量纲、词义 ID 和排序后的反义词。短与长、短与高的轴可以不同。抽取时保留歧义，只有两侧共有唯一词义轴时才比较。

16 组预冻结合成对照全部符合标注，包含 5 个支持、5 个矛盾和 6 个证据不足。额外变异回归覆盖相同六字段掩盖方向错误、篡改证据位置、时间变化、身高与位置高低混淆。以上均为开发样例。

## 离线复现

沿用 v12 的开发依赖。公开测试直接读取冻结的句法及词义投影，无需模型服务。

```powershell
python -m pytest -q scripts/tests/test_operands.py
```

本机私有历史回放使用只读的 v8、v11、v12 三份原始归档。输出必须为新目录。

```powershell
$e = Join-Path $HOME 'Documents/edu-homework-grader-evals'
$run = Join-Path $e ('operand-replay-' + [guid]::NewGuid())
$env:PYTHONPATH = @('apps/api/src','services/generator/src','services/grader/src','packages/processor-policy/src','scripts') -join [IO.Path]::PathSeparator
python scripts/diagnose_operands.py "$e/reading-review-v8.zip" "$e/reading-v11-semantic/reading-events-v1.zip" "$e/reading-v12-evidence/reading-relations-v1.zip" $run
if ($LASTEXITCODE) { throw 'Replay failed' }
$receipt = Get-Content docs/examples/operand-pilot-v1.json -Raw | ConvertFrom-Json
if ((Get-FileHash "$run/operand-pilot-v1.zip").Hash -ne $receipt.archive.sha256) { throw 'Receipt mismatch' }
```

两套本机输入在哈希种子 42 和 97 下生成逐字节相同的报告、124 条逐点记录、回执和 ZIP。压缩包保存在用户文档目录的 `edu-homework-grader-evals/reading-operand-pilot-v1` 与工作树的 `artifacts/ai-evaluation/operand-pilot-v1`。未将私有历史原文提交到 Git。另行重建的 v12 ZIP 与原始归档哈希相同。未调用 OpenAI 或 Qwen。
