# 英语阅读跨句实体归属离线复核

后续的[题干、原文和作答三方复核](reading-triad.md)沿用 17 篇原文的独立标注，另对全部 2,064 份历史作答做了离线回放。

基线为 [PR #196](https://github.com/henryxu1008/edu-homework-grader/pull/196) 合并后的 `53efb38`。输入核对见 `3416e55`，证据契约和检索见 `fc6e57d`，离线对照见 `fe83463`。[公开回执](examples/reading-entity-paths-v1.json)记录代码、数据、模型版本及汇总数字。

**34 条目标路径中，完全移除增强依存后的基础句法覆盖了 12 条的证据位置，组合检索覆盖了 22 条。** 在 17 篇原文中，两条路径都覆盖的有 9 篇。全部结果只供教师复核。没有调整历史候选、自动分数或生产配置。历史样本已经揭盲，本次开发包含基于失败分析的迭代，不能用它估计新题正确率。

## 标注范围和独立性

沿用[差值操作数试验](operand-pilot.md)的 33 个差值角色未绑定点和 19 个运算不一致点。一些评分点共享原文。以原文去重，得到 17 篇、88 句，每篇有两个待查主体。另保留同一组原文上的 34 个主体互换对照。原试验中的其他对照没有混入本次统计。

两名独立 AI 标注代理分别只读原文和题干，不看历史评分、学生作答、模型提取结果或对方标注。每条路径从待查实体出发，标到最终数量所在事件，逐步记录句子编号、两个原文片段、相邻步骤间的联系和额外需要的证据句。两份标注都保留。第三轮裁定由主代理完成，未经过人工教师复核。

| 标注项目 | 两份独立结果一致 |
| --- | ---: |
| 整篇原文的两条路径 | 12/17 |
| 主线句序 | 34/34 |
| 路径及补充句全部一致 | 26/34 |
| 单步句子编号与两端片段 | 76/78 |
| 片段边界 | 154/156 |
| 连接类型 | 41/44 |
| 额外证据句列表 | 31/34 |

裁定后有 24 条两步路径和 10 条三步路径。8 条路径还需 9 处补充证据。裁定者另标出谓词位置和 9 处省略谓词，这部分没有计入双份标注一致率。首稿 `gold.json` 原样保留，`gold-r2.json` 取消了一处原文实际有谓词的省略标记。标注片段在指定句中必须唯一。

## 实现与限制

旧六字段无法独立表达一条路径上的全部参与者和引文。尤其当“在某处记录了某物的数量”同时有地点、被测物和测量值时，把三个角色缩成两端会丢失主体。新脚本只做离线旁路，保持原有评分入口及旧归档不动。

- 模型输入只含原文。语义角色模型看到带谓词标记的句子，指代模型看到整篇原文。检索另外使用原有评分点的两个主体名称，不读取标准数值、作答、历史运算和裁定路径。题干用来记录主体的唯一逐字位置。34 个主体中有 30 个能这样定位，组合命中的 22 条里有 18 个。因此本轮仍依赖已知主体。
- 复用 v12 冻结的 spaCy 句法和 pyBART 增强依存。使用 [PropBank T5 Small](https://huggingface.co/cu-kairos/propbank_srl_seq2seq_t5_small) 生成谓词角色，使用 [spacy-coref 0.1.1](https://pypi.org/project/spacy-coref/0.1.1/) 及其 ONNX 模型生成指代候选。两次采集都在断网 CPU 容器内完成。108 次谓词输入保留 3 个空结果，通过原文定位和句法检查后有 87 个可用框架。指代采集覆盖 17 篇，得到 37 个簇、89 个提及。
- 用 NetworkX 构建沿句序前进的事件图。同一谓词的测量角色要保留明确主语。若通过时间或位置角色到达数量，必须另有与句法主语绑定的独立语义角色。不能把地点当成被测物。生成结果漏掉的竞争主体和其他数量也要回到原句依存范围核对。同一句法位置的多份解析合并为一份候选。重复、指代和词项交叠只提供查找依据。
- `reading-path-fact-v1` 的 Pydantic 契约包含原文及题干摘要、主体位置、逐步谓词与论元、剩余角色、连接证据、补充句和数量锚点。行号从 1 开始，字符区间为原文 Unicode 零起点、左闭右开。复用原有数量解析和 `reading-operands-v1`。只有能在本地片段中独立核验的差值才记录方向和基准。不推测缺失的运算。重新绑定时从冻结观测重建两个位置，拒绝篡改、顺序错误或不匹配的原文。
- 针对主体交换、反向遍历、并列主体、跨谓词错配、竞争先行词、截短的修饰语、测量增量与终值混淆做合成回归。没有按文章编号、原句或答案数值分支。保守的角色检查会遗漏有效改写。当前唯一动作是 `teacher_review`。

## 七组离线对照

合并前独立复核发现，原回执的三组非增强框架在判断同一谓词的影响范围时仍然读取了 pyBART 的增强边。该共享过滤器下三组证据位置覆盖分别是 15、10、11。保留原 ZIP 和回执，使用 [隔离对照回执](examples/reading-retrieval-isolation-v1.json) 补充修正。下表的基础句法、语义角色、语义角色与指代三组在生成框架和检索前均移除了增强边。后两组仍用基础句法核对谓词、论元、范围和数量。其余四组沿用增强输入。

“局部步骤”要求谓词位置、句子编号、省略状态吻合，且两个角色分别覆盖裁定片段。“主线”还要求步骤数和顺序一致，最终数量落入对应的目标片段。“含补充句”再要求额外句子编号集合完全一致。这里比较的是证据位置覆盖，未逐项判定连接语义、角色释义、运算、单位或学生作答的正确性。

| 输入 | 局部步骤 / 78 | 返回路径 / 34 | 主线 / 34 | 含补充句 / 34 | 双路径覆盖 / 17 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 基础句法 | 67 | 12 | 12 | 12 | 3 |
| 增强句法 | 74 | 20 | 20 | 20 | 8 |
| 语义角色 | 52 | 13 | 10 | 9 | 2 |
| 语义角色与指代 | 52 | 13 | 10 | 10 | 3 |
| 增强句法与指代 | 74 | 20 | 20 | 20 | 8 |
| 增强句法与语义角色 | 74 | 22 | 22 | 21 | 8 |
| 三者组合 | 74 | 22 | 22 | 22 | 9 |

增强依存贡献最多。组合检索没有把终点落入另一主体的标注数量片段，仍有 12 条未返回。逐阶段核对时，4 条缺少完整局部角色，8 条已有各步的局部证据但无法跨句连接。这个分解按最早缺失阶段统计，后续仍可能缺证。22 条里有 21 条能解析局部数量，只有 2 条能抽取独立的显式差值结构。

将 44 个标注连接的两端与原始指代簇比较，允许一个片段包含另一个。重复称呼有 10/15 对落在同簇，别称 2/7，指代或替代 2/5，关联推断 1/17。落在同簇也可能是误连。应把同一实体的重复提及，与两个不同实体之间的关联分开验证，优先补有来源的关联边及对应的反事实。

交换两个输入位置后 34/34 个结果随主体保持一致。对组合检索的路径逐步撤去对应句的所有事件框架，50/50 次停止归属。该实验只撤去主线事件框架，没有模拟重新解析改写后的整篇原文。

## 历史评分点映射

| 组别 | 评分点 | 原文证据位置覆盖 | 同时满足数量锚点在旧原文引文内 |
| --- | ---: | ---: | ---: |
| 差值角色未绑定 | 33 | 19 | 19 |
| 运算不一致 | 19 | 15 | 14 |
| 同原文的主体互换对照 | 34 | 22 | 21 |

最后一列只检查旧六字段中原文引文的唯一位置是否包含数量锚点。多份作答可以复用同一条原文路径。52 个目标点中 34 个具有原文路径，互换对照也有 22 个，这说明只看原文无法验证学生把量归给了谁。原有 99 个未解决点仍按原口径保留。下一步需独立抽取题干与作答的主体、谓词、数量和比较基准，再用错主体、错方向及证据缺失的对照检查。正式验收要另取未见材料并提前冻结标注和评测口径。

## 版本与离线重放

从仓库根目录运行，使用项目 Python 环境及 `scripts/requirements-reading-multifacts.txt`。版本见回执。历史归档只读，输出必须使用新目录。重放无需模型、服务或 API 密钥。

```powershell
$e = Join-Path $HOME 'Documents/edu-homework-grader-evals'
$run = Join-Path $e ('path-replay-' + [guid]::NewGuid())
$env:PYTHONPATH = @('apps/api/src','services/generator/src','services/grader/src','packages/processor-policy/src','scripts') -join [IO.Path]::PathSeparator
$inputs = "$e/reading-entity-paths-v1/reading-paths-v1.zip"
$expected = Get-Content docs/examples/reading-entity-paths-v1.json -Raw | ConvertFrom-Json
if ((Get-FileHash $inputs).Hash -ne $expected.archive.sha256) { throw 'Input mismatch' }
python scripts/diagnose_paths.py "$e/reading-review-v8.zip" "$e/reading-v11-semantic/reading-events-v1.zip" "$e/reading-v12-evidence/reading-relations-v1.zip" "$e/reading-operand-pilot-v1/operand-pilot-v1.zip" $inputs $run
if ($LASTEXITCODE) { throw 'Replay failed' }
if ((Get-FileHash "$run/reading-paths-v1.zip").Hash -ne $expected.archive.sha256) { throw 'Replay mismatch' }
python scripts/isolate_retrieval.py "$e/reading-review-v8.zip" "$e/reading-v11-semantic/reading-events-v1.zip" "$e/reading-v12-evidence/reading-relations-v1.zip" "$e/reading-operand-pilot-v1/operand-pilot-v1.zip" $inputs "$run/isolation.json"
if ($LASTEXITCODE) { throw 'Isolated replay failed' }
if ((Get-Content "$run/isolation.json" -Raw).Replace("`r`n","`n") -cne (Get-Content docs/examples/reading-retrieval-isolation-v1.json -Raw).Replace("`r`n","`n")) { throw 'Isolation mismatch' }
```

私有 ZIP 保存 2 份独立标注、2 版裁定、原文与模型输入输出、事实结构、17 份事件记录、238 条对照路径和 86 条历史映射。模型权重不入包。双份归档位于用户文档的 `edu-homework-grader-evals/reading-entity-paths-v1` 与本工作树的 `artifacts/ai-evaluation/reading-v13`。只有去除原文的汇总回执进入 Git。

使用两套历史输入和哈希种子 42、97，分别从原始文件及冻结 ZIP 回放。两次报告、JSON Schema、路径、框架、历史记录、回执及 ZIP 逐字节相同。Windows 离线回归通过 468 项。Linux 断网容器增加依存采集和上下文阅读用例，通过 533 项。两套回归有重叠，均含 94 项新增合成测试。
