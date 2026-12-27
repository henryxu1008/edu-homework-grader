# 阅读事实关系与跨句证据 v1

基于 [PR #195](https://github.com/henryxu1008/edu-homework-grader/pull/195) 的合并提交 `160a7a1`。本轮沿用 [v11 的样本分组](reading-events.md)，仅在离线脚本里验证。生产判分、教师复核界面和学习事件保持原样。所有历史数据均已揭盲。

**结论**　原 102 个误拦点中，上轮前已有 1 个通过离线核验。本次在剩下的 101 个点中找到 2 个证据完整的复核候选，两点属于同一份作答。另有 99 个点继续保留复核。当前证据不足以调整自动给分。

## P8　关系表示

`scripts/relation_math.py` 定义 `reading-relation-v1`。先核对主体、谓词、计量对象、接收者、比较对象和分母，再用 Fraction 与已有 Pint 单位白名单比较。缺失角色、量纲不一致或方向不能确定时保留证据不足。

| 关系 | 验证约束 |
| --- | --- |
| 计数、测量 | 计数须非负，测量须有单位。计量对象保留有区分意义的修饰词 |
| 差值 | 主体减去比较对象。交换两者时变号 |
| 比值 | 有序的分子和分母。对调时取倒数，涉及零的反向比较弃判 |
| 速率 | 分子与分母分别换算。保留分母的实体或维度 |
| 标识符 | 逐字比较，保留前导零 |

这里的数值能力以已完成角色绑定为前提。历史提取只有参与者、引文、运算、单位、基准、数值六个字段。它无法分别标识事件与比较项，也不能证明某个自由文本基准究竟是分母、接收者还是参照点。原始引文里两个数值相同也不能补齐这些字段。

## P9　跨句归属

1. 在断网容器里使用本机 spaCy 3.8.21、en_core_web_trf 3.8.0 和 pyBART 2.2.6 为去重的 52 篇全文及两组合成文本生成句法快照。旧归档的句法只覆盖题干、回答和选中引文，可能漏掉引文外的竞争主体。输入只包含文本，快照通过原始文本哈希关联。
2. 用 [NLTK VerbNet 读取器](https://www.nltk.org/api/nltk.corpus.reader.verbnet.html) 解析 [VerbNet 3.3](https://github.com/cu-clear/verbnet) 的语义谓词和论元顺序，继承父类框架。474 个动词获得相关角色。对只有位置框架的动词，额外比较 [WordNet](https://www.nltk.org/howto/wordnet.html) 第一动词词义、运动类别和介词短语框架。只有显式指向内部或表面的方向介词才使用这项补充。合并投影共 502 个动词。词义仍可能存在歧义。
3. 用 NetworkX 有向多重图保存主体、搬运物、目的地和测量值之间的边。每条记录保留原句编号、谓词、词类来源和字符范围。被动态依照施事与受事还原。省略谓词时要求有并列依存证据和各自的目的地。限定修饰语参与跨句匹配。
4. 从被引用的数量逆向核验唯一归属，检查全文里的竞争值、竞争施事和其他去向。再逐句检查引用是否完整。该图只覆盖有明确角色的传递及测量事件，无法可靠解释任意指代、嵌套条件或隐含比较。复杂并列、歧义、非断言可能引发保守弃判。

## P10　证据完整性

题干中的对象必须受目标谓词或按单位询问的属性支配。作答中的主体和数量必须来自同一个完整分句。两侧各自用 `relation_witness.verify_value` 对原始引文及所在陈述复算，避免模型在两侧抄错同一个数后相互印证。

- 两条完整事实对齐且量值相同，才有支持证据。列为历史候选还需通过旧版的独立数量校验与原有语义条件。
- 只有两侧分别有证据、关系相同且值不同时才记为矛盾。抽取结果和自身引文冲突仅表明抽取不可信。
- 从 2 个历史候选逐一删除必要证据 6 次、调换主体 2 次、将两侧数值同时改错 2 次。10 次均返回证据不足。
- 72 个互换对照点中，0 个获得支持，2 个可证明矛盾，70 个证据不足。另 25 个上下文评分点单独保留。共 107 份作答、198 个评分点。

### 99 个未解决点

按首个未满足的条件互斥统计。具体的 `reason` 和证据位置保存在私有逐点记录中。下表反映验证器能力边界，不能据此认定学生答错。

| 首个缺口 | 点数 |
| --- | ---: |
| 尚未建立差值、比值、计数、速率的完整角色证据 | 33 + 8 + 9 + 2 |
| 原文和回答抽取的运算类型不一致 | 19 |
| 缺明确主体 | 16 |
| 测量基准尚未解析 | 5 |
| 原文或回答无法形成唯一证据链 | 6 + 1 |

历史端到端核验目前只接入能够直接定位的测量关系。旧六字段记录不能直接套用六种关系的数值比较器。下轮优先独立标注两侧的事件、操作数、单位作用域、方向和引用位置，再评估抽取与角色绑定的召回率。对同一事件要区分“相隔多久”和“相对某基准高多少”，两类差值的操作数不同。

## P11　冻结与回归

[公开回执](examples/reading-relations-v1.json) 记录源码、依赖、两个源归档、语法和词义投影、合成对照与逐点输出摘要。两个标签提交为 `d609a35` 和 `1be0ed7`。合成对照由单独的标注步骤生成，未使用历史作答。其中若干反例共享一个语境，端到端用例复用了一个段落。增强版也参考了词义基线的漏判，以下仅为开发回归。

| 固定开发对照 | 完全符合标注 | 误支持 | 误判矛盾 |
| --- | ---: | ---: | ---: |
| 六种已绑定关系 | 25 / 25 | 0 | 0 |
| 跨句归属，仅 VerbNet | 24 / 26 | 0 | 0 |
| 同一组归属，加入 WordNet | 26 / 26 | 0 | 0 |
| 题干、原文、作答、数量与引用联合核验 | 12 / 12 | 0 | 0 |

路径的句子顺序也必须符合标注。词义增强前漏掉两条液体流向路径。另有测试覆盖反转句序、删掉路径中的任一句、替换主体、否定问题、嵌套主语、相互矛盾的回答和复合数量截断。

在已安装项目开发依赖和 `scripts/requirements-reading-multifacts.txt` 的环境中，可运行以下命令。CI 只需要公开合成快照，无需下载词典或模型。

```powershell
$tests = @(Get-ChildItem scripts/tests/test_relation*.py | ForEach-Object FullName)
python -m pytest -q @tests
```

### 私有回放

完整语法和逐点轨迹只存在于本机开发归档。归档器按文件名排序，固定时间戳，逐项回读后独占写入。主副本位于用户文档目录，第二份位于工作树的 `artifacts/ai-evaluation/reading-v12`，两份均在本机。保留原始 v8 和 v11 压缩包。清单及合成对照纳入 Git，未提交真实答题内容。

在仓库根目录运行，使用公开回执中的依赖版本。第一次加载旧证据会核对 v8 与 v11 哈希并重现 v11 逐点输出。下列命令将解压到全新目录，回放全程无需模型服务。

```powershell
$e = Join-Path $HOME 'Documents/edu-homework-grader-evals'
$receipt = Get-Content docs/examples/reading-relations-v1.json -Raw | ConvertFrom-Json
$zip = Join-Path $e 'reading-v12-evidence/reading-relations-v1.zip'
if ((Get-FileHash $zip).Hash -ne $receipt.archive.sha256) { throw 'Archive mismatch' }
$run = Join-Path $e ('relation-replay-' + [guid]::NewGuid())
Expand-Archive -LiteralPath $zip -DestinationPath $run
$env:PYTHONPATH = @('apps/api/src','services/generator/src','services/grader/src','packages/processor-policy/src','scripts') -join [IO.Path]::PathSeparator
python scripts/diagnose_relations.py "$e/reading-review-v8.zip" "$e/reading-v11-semantic/reading-events-v1.zip" "$run/inputs/full.json" "$run/inputs/combined.json" "$run/replayed"
if ($LASTEXITCODE) { throw 'Replay failed' }
foreach ($name in @('history.jsonl','synthetic.json','report.json')) {
    $expected = $receipt.files.PSObject.Properties["results/$name"].Value
    if ((Get-FileHash "$run/replayed/$name").Hash -ne $expected) { throw $name }
}
```

本机在两个哈希种子 42、97 下分别使用两套旧归档副本及独立重建的词义投影。逐点结果、合成结果、报告、回执和 ZIP 均逐字节一致。完整回放无需安装 NLTK。重新构建词义投影时，在独立开发环境安装 NLTK 3.10.4，将 [NLTK 数据索引](https://github.com/nltk/nltk_data/blob/gh-pages/index.xml) 中的 verbnet3 和 wordnet 放在 NLTK_DATA 下的 corpora 目录，执行 `python scripts/relation_frames.py <verbnet3.zip> <wordnet.zip> <新输出文件>`。构建脚本校验两份数据的 SHA-256。[WordNet 3.0 许可](../scripts/tests/fixtures/WordNet-LICENSE.txt) 随投影保存。

下一次独立评测应另选未使用的篇章、问题和作答，按篇章隔离开发集，事先冻结关系标注、证据路径、盲测判定标准及代码与模型版本。先比较漏证、错主体和明确矛盾各自的变化，再决定是否进入真实验收。本轮未调用 OpenAI 或重跑 Qwen。
