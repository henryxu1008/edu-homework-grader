# 阅读多事实与数量归属离线实验 v2

[后续语义事件实验](reading-events.md)沿用本版的 101 个残余点，分别评估事实提取、指代和题干条件下的数量关系。

**结论**　暂时保留教师复核。对[上一轮角色回放](reading-role-replay.md)剩余的 102 个评分点，四种配置各只找回 1 个，仍有 101 个。B 组整份作答一致数保持在 597/688。未达到暂定的 70 点开发目标。更换句法模型和增强依存边对这组历史作答没有带来额外增益。

实验代码为 `bc07f6e3e8e29cbf28ae2486046ecc440ea178ee`。只在离线诊断脚本和测试中调用。完整的统计、软件版本、两种句法快照及各项结果的 SHA-256 见[机器可读回执](examples/reading-multifacts-v2.json)。本轮没有调用 OpenAI 或 Qwen，没有改动生产配置、原始盲测或实际评分。

[初版回执](examples/reading-multifacts-v1.json)保留原始结果。初版把两组并列关系中一侧物体匹配当作双方都匹配，曾找回 3 个点。修正后逐边确认中心名词，两例对称反例通过，原先的两个点因归属不足重新留给教师。

## 先区分没有事实和没有引文

按第一项拦截原因统计，最常见的是无法证明引文中的数量归谁。把它同作答侧的事实提取和对齐状态交叉统计，才看得出有效的修复顺序。下表使用 transformer 加 pyBART，每个未找回的点只出现一次。

| 第一项拦截原因 | 整份作答未提取到候选事实 | 有候选，当前点未匹配 | 已匹配，仍受保护 | 合计 |
| --- | ---: | ---: | ---: | ---: |
| 原文实体到数量的引文路径不足 | 19 | 26 | 5 | 50 |
| 历史语义校验或其他保护条件未通过 | 13 | 5 | 2 | 20 |
| 题干中的目标实体无法唯一识别 | 7 | 4 | 0 | 11 |
| 未找到符合角色约束的作答事实 | 6 | 5 | 0 | 11 |
| 超出显式命名的双目标范围 | 8 | 1 | 0 | 9 |
| 合计 | 53 | 41 | 7 | 101 |

例如，50 个引文路径不足的点中，45 个同时缺少已对齐的作答事实。即使补齐这 50 条引文路径，沿用现有作答提取与匹配结果，最多也只有 5 个点能进入后续检查。表中的“未提取到”表示保守的提取器没有产出可核验的事实，学生可能已经给出了答案。“未匹配”也可能受题干目标或适用范围影响。

在 86 个来自双评分点题目的误拦点中，小模型和 transformer 分别为 17 个、19 个建立了原文归属路径。对有完整引文的 628 个双目标评分点，小模型建成 125 条路径，transformer 建成 127 条。仅互换目标实体的反例都未连通。这项检查只衡量原文路径，不能推断作答正确。

## P0 至 P3 做了什么

1. **P0 固定比较对象。** 从[冻结版 v8](reading-v8-evaluation.md)校验原始归档和对应源码，复核 2,064 份作答，绑定请求、顺序、缓存和评分点。历史官方模型支持、混合保护拦下且参考答案应支持的 B 组点有 103 个。扣除 v9 已恢复的 1 个，剩下 102 个，涉及 45 题、71 份作答，其中 99 个的历史引文覆盖全部要求行。额外固定 8 组合成题及 48 份作答，包含重排、省略、互换、干扰和歧义。
2. **P1 先对齐角色，再比较数值。** 用 [SciPy 的线性分配](https://docs.scipy.org/doc/scipy/reference/generated/scipy.optimize.linear_sum_assignment.html)约束每条作答事实至多对应一个评分点。每个点评估不匹配选项，并排除当前边再求解来检查是否有等价方案。身份不唯一时保留证据不足。数值和答案顺序不能用来挑选配对。复用项目的 number-parser、Pint 与分数比较，区分支持、矛盾、证据不足。
3. **P2 分离解析与判断。** 在独立断网进程用 spaCy 3.8.21、en_core_web_sm 和 en_core_web_trf 3.8.0 采集同一批 1,113 个去重文本。pybart-nlp 2.2.6 只提供可溯源到真实词元的增强边，跳过虚拟节点和不确定关系。两种判断各读同一份基础解析。保留分句、复合数词及共享主语、谓词、单位、分母的原文坐标，禁止跨句借用作答成分。
4. **P3 关联题干、原文和作答。** 用 NetworkX 在当前评分点可引用的原文范围内构图。核对实体、修饰词、介词关系和竞争实体，遇到多条歧义路径则放弃。历史回放仅考虑原语义支持、作答完整、各项检查一致，且只因数量或归属受保护的候选。题干身份、原文路径、单一作答引文范围、被测物及数量限定均须通过。没有按题号、答案或特定数值放行的分支。

### 合成对照

| 作答侧输入 | 正确评分点 | 整份一致 | 正确支持 | 正确识别矛盾 | 正确识别证据不足 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 人工结构化事实 | 96/96 | 48/48 | 47/47 | 20/20 | 29/29 |
| spaCy 小模型 | 89/96 | 42/48 | 42/47 | 18/20 | 29/29 |
| 小模型加 pyBART | 92/96 | 45/48 | 44/47 | 19/20 | 29/29 |
| spaCy transformer | 91/96 | 44/48 | 43/47 | 19/20 | 29/29 |
| transformer 加 pyBART | 94/96 | 47/48 | 45/47 | 20/20 | 29/29 |

合成题给定目标实体、动作、对象和来源行。第一行还给定作答侧结构化事实，用于隔离匹配算法。后四行从作答文本提取事实。四组都未把不支持的点判为支持，也未新增错误矛盾。这些结果不能替代从原文自动构建目标的端到端验收。

历史回放另用 v8 留存的证据和题干。候选生成不访问参考标签、作答类别、原分数或参考引文行。生成之后才与 v9 的已支持集合取并集，模拟增加候选的效果。四组均无新增误支持或引文不完整的新增支持，零分误给分 0/476，数量互换误给分 0/36。并集方式无法评估撤销旧支持的能力。所有数字限定于已揭盲的 B 组开发回放，不能推广到整套 v8 或独立盲测。

## 如何复现和保存

本轮 Python 回归通过 3,017 项，跳过 60 项，另有两条依赖弃用警告。断网 Linux 容器通过 158 项，其中覆盖 Windows 缺少英语模型而跳过的 52 项。剩余跳过项目涉及 pyBKT、Compose 联调和 OpenAI 集成。修正后多事实专项回归共 95 项，已纳入 CI。各测试范围有重叠。

日常回归使用仓库中的合成数据与解析快照，无需模型权重或 v8 私有归档。在装有项目开发依赖的 Python 环境执行以下 PowerShell 命令。完全断网安装时需预先备好依赖轮包。

```powershell
python -m pip install --only-binary=:all: -r scripts/requirements-reading-multifacts.txt
$files = Get-ChildItem services/grader/tests/test_*multifact*.py,scripts/tests/test_*multifact*.py
python -m pytest -q services/grader/tests/test_reading_assignment.py @($files.FullName)
```

完整的本地版本包为 `reading-multifacts-v2.zip`。其中有基线、文本清单、两套语法快照、四份逐条轨迹、两份报告以及分文件清单。用仓库回执核对整包后再解压。历史 v8 归档仍单独保存。文本、词元、原始引文和逐条轨迹均视为敏感数据，不提交 Git。

```powershell
$receipt = Get-Content docs/examples/reading-multifacts-v2.json -Raw | ConvertFrom-Json
$dir = Join-Path $HOME 'Documents/edu-homework-grader-evals'
$bundle = Join-Path $dir 'reading-v10-multifacts/reading-multifacts-v2.zip'
$v8 = Join-Path $dir 'reading-review-v8.zip'
if ((Get-FileHash $bundle -Algorithm SHA256).Hash -ne $receipt.local_bundle.sha256) { throw 'Bundle mismatch' }
$run = Join-Path $dir ('replay-' + [guid]::NewGuid())
Expand-Archive -LiteralPath $bundle -DestinationPath $run
foreach ($m in 'sm','trf') {
    $pin = $receipt.models.$m
    python scripts/diagnose_multifacts.py $v8 "$run/baseline" "$run/syntax/$m.json" "$run/new-$m" --sha256 $pin.syntax_sha256
    if ($LASTEXITCODE) { throw 'Replay failed' }
    if ((Get-FileHash "$run/new-$m/report.json").Hash -ne $pin.report_sha256) { throw 'Report mismatch' }
    foreach ($arm in 'basic','enhanced') {
        if ((Get-FileHash "$run/new-$m/$arm.jsonl").Hash -ne $pin.arms.$arm.trace_sha256) { throw 'Trace mismatch' }
    }
}
```

逐字节复现使用回执中的源码与依赖版本。本次两份 v8 归档副本分别使用 Python 哈希种子 42 和 97，共用相同的解析快照，报告和逐条轨迹完全一致。这个检查没有重新运行解析模型。

如需重新生成基线和快照，应新建独立目录。前两条使用项目开发环境，后两条分别在预装解析模型和 pyBART 的隔离环境中运行。采集环境为 Linux Python 3.13，transformer 使用 CPU。采集后记录新的摘要，禁止把新解析写回 v8。

```powershell
$fresh = Join-Path $dir ('study-' + [guid]::NewGuid())
python scripts/freeze_reading_multifacts.py $v8 "$fresh/baseline" --frozen-source "$dir/reading-v8/replay-source/code-v8.zip"
python scripts/multifact_inputs.py $v8 "$fresh/baseline" "$fresh/texts.json"
python scripts/capture_multifact_syntax.py "$fresh/texts.json" "$fresh/sm.json" --model en_core_web_sm --enhanced
python scripts/capture_multifact_syntax.py "$fresh/texts.json" "$fresh/trf.json" --model en_core_web_trf --enhanced
```

每次修改解析、合成样本、评分契约或程序版本后，在新路径生成新回执和轨迹。现有脚本拒绝覆盖，重放时核对输入、摘要、结构和版本。更新合成预期需要保留旧版本，解释此前与新版本的差异。

## 下一步

优先在新的开发材料上标注相对量、倍率、分母、比较基准、跨句所指和事件角色，单独测量提取召回率、角色匹配和引文覆盖率。当前的保守提取器仍要求可分离的量和明确的角色，复杂比较及省略经常失去候选。先检验能否恢复这些结构，同时保持对互换、限定丢失及错归属的拒绝能力。只换更大的句法模型或放宽引文条件都缺少本轮数据支持。

独立盲测需另备未见过的篇章、问题和答案，按篇章及事实关系去重，预先冻结评分点、引用范围、版本和通过标准。候选与旧评分应各自完整运行并分别封存结果，再揭盲检查误支持、漏支持和复核量。本次开发材料不进入正式验收。
