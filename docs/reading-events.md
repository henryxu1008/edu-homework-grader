# 阅读语义事件与指代实验 v1

后续的[事实关系与跨句证据实验](reading-relations.md)沿用这份归档，对两侧引文分别复算，并核对跨句证据是否完整。

本轮从 [PR #194](https://github.com/henryxu1008/edu-homework-grader/pull/194) 合并提交 `a88e997` 开始。沿用[多事实实验 v2](reading-multifacts.md) 的校正基线。原先 102 个误拦点中仅 1 个通过了前一轮的离线验证，剩下 101 个。

**结论**　保留教师复核。分开提取原文与作答，再按题干目标核对，可以找出 3 个数值有独立证据的候选。它们均未通过既有的跨句归属路径校验。本轮没有新增自动给分点。所有功能位于离线脚本、测试和回执中。生产配置、运行时评分、教师界面和学习事件均未变更。

## 证据与比较条件

- **P4**　在首次推理前以 `9d05bb2` 冻结 30 份新合成开发文本和 31 个事件，包含转移、被动、并列、换序、比例、相对变化、跨句回指、歧义与非断言。人工结构是原文中的施事、动作、数量、对象、另一参与者或基准五列，另存指代词与先行词。每个标注都能定位到唯一原文片段。样本由开发代理编写，未经过独立教师复标。
- **P5**　使用 [GLiNER2 2.2.2](https://github.com/fastino-ai/GLiNER2) 和[固定的 base 权重](https://huggingface.co/fastino/gliner2-base-v1/tree/f9634218e53580c56edf0de97ca1a7d3f1c2354e)直接提取结构化事件。阈值 0.5。保留原始候选、置信度及字符范围。比较时用已有 SciPy 全局分配匹配角色，数值不参与选择配对。角色检查复用 spaCy 依存、已有事件结构、Pint 和 number-parser。
- **P6**　用 [spacy-coref 0.1.1](https://pypi.org/project/spacy-coref/0.1.1/) 及[固定 ONNX 权重](https://huggingface.co/talmago/allennlp-coref-onnx-mMiniLMv2-L12-H384-distilled-from-XLMR-Large/tree/5d20fd4ab84224b0659c4ee37943d9caf460751d)提取簇。保留原始字符位置。另测两模型一致且不存在同类竞争名词时的保守链接。拒绝未定位、倒指、互相矛盾及跨角色借用。
- **P7**　使用本机 [Qwen3-14B Q4_K_M](https://huggingface.co/Qwen/Qwen3-14B-GGUF/tree/530227a7d994db8eca5ab5ced2fb692b614357fd) 和 [llama.cpp b13525](https://github.com/ggml-org/llama.cpp/releases/tag/b13525)，仅连接回环地址。第一次仅给原始文本。第二次为每个请求提供题干、目标名和一段文档，原文与作答使用独立请求。未提供参考数值、得分、标签、拦截原因或另一侧文档。

第一组清单包含新开发文本 30 份、v10 合成作答 48 份、历史误拦作答 71 份和历史数量互换反例 36 份，共 185 份，以文本摘要排序。三种模型均完整返回。第二组另有 52 份原文及 107 份历史作答。两组都属于开发诊断，历史样本来自已揭盲 v8 的 B 组。没有调用 OpenAI，未发起新盲测。

## 多事实提取与指代

事件完整命中要求五个字段逐字匹配。每个预期事件最多匹配一次。缺失、重复、无法定位的输出会降低指标。某段文本所有事件正确且无多报，才算整段一致。

| 30 段开发文本 | 预测事件 | 命中事件 / 31 | 整段事件一致 / 30 | 非断言产生事件 / 3 |
| --- | ---: | ---: | ---: | ---: |
| GLiNER2 | 33 | 12 | 8 | 3 |
| Qwen | 42 | 26 | 15 | 3 |
| GLiNER2 加严格句法核对 | 4 | 4 | 7 | 0 |
| Qwen 加严格句法核对 | 11 | 11 | 14 | 0 |

Qwen 的 31 个数量字段均命中，施事命中 28 个，带额外参与者或基准的 15 个字段命中 12 个。否定、条件句和问句在两个原始模型中均产生了事件。严格核对阻止这三例误报，也让 Qwen 少保留了 15 个正确事件。五列的最后一列同时表示接收人、分母和比较对象，无法单独保证关系方向正确。

| 同一批文本的指代链接 | 正确链接 / 10 | 歧义仍选定对象 / 4 | Qwen 事件与所需链接同时正确 / 10 |
| --- | ---: | ---: | ---: |
| Qwen 原始链接经字面验证 | 7 | 4 | 5 |
| spacy-coref 经先行词检查 | 9 | 1 | 6 |
| 两者一致且无竞争名词 | 7 | 0 | 5 |

两模型可能共同选择同一错误先行词。额外检查同类名词减少误连，也会拦下正确指代。联合指标要求事件保留原始代词，且链接本身正确。把代词直接替换成猜出的名字不能计入。样本只有 4 个歧义反例，不能据此推断上线误连率。

## 迁移到旧样本的效果

v10 的 48 份合成作答共有 96 个评分点。原有 transformer 加 pyBART 在人工标注目标条件下判对 94 个。额外要求 GLiNER2 或 Qwen 提取结果与旧局部证据吻合后，分别判对 65 个和 62 个，两条路径均未出现错误支持。严格串联显著降低覆盖率，不建议将它设为新的评分门槛。

历史回放中，直接提取后再要求旧句法和题干角色都匹配，两个模型都无法匹配剩余 101 个点。部分文本包含省略、复杂比较、共享单位及多重限定。局部解析失败时，上游新模型的结果无法进入下一步。

### 分开提取原文与作答

第二组把运算类型、单位、比较基准、精确有理数、参与者引文及数量引文分开。每个目标只比较自己的两侧，禁止按数值相同在各目标间重新配对。数值用 Fraction 比较。每一层都保留上一层的约束。

| 条件 | 残余正例 / 101 点 | 数量互换反例 / 72 点 |
| --- | ---: | ---: |
| 生成的数值相同 | 79 | 0 |
| 运算、单位、比较基准也一致且基准可定位 | 29 | 0 |
| 两侧片段可唯一定位，数量引文没有被多个目标重复使用 | 9 | 0 |
| 参与者和旧引用范围也相符 | 6 | 0 |
| 通过原语义保护并能用旧数量引擎核对两侧字面证据 | 3 | 0 |
| 同时具有 v10 原文实体到数量的完整路径 | 0 | 0 |

数值相同的样本中，20 个运算字段、21 个单位字段和 19 个比较基准字段不一致，原因有重叠。当前比较采用规范空白和大小写后的严格文本相等，会拒绝一些等义改写。另有 6 个点的比较基准无法按原文定位。3 个候选只说明原始数值证据值得教师复查。两侧数值一致也可能只是把同一错值归给同一错误角色。

72 个互换点均未出现数值一致，其中 16 个可定位的同类关系数值不同。其余存在关系不一致或证据缺口。不能把全部 72 个点记为成功识别矛盾，也不能用这组单一类型的负例估计总体误给分率。

## 性能与版本管理

Qwen 使用 RTX 3060、Windows Vulkan、3 个并发槽位、总上下文 9,216、温度 0、种子 42、关闭推理输出。两组共 344 次正式开发请求，另有两次独立的连通性探针，不计入统计。输出上限为 280 个 token，请求总超时为 35 秒。

| Qwen 请求 | 成功 | 中位数 | P95 | 超过 7 秒 |
| --- | ---: | ---: | ---: | ---: |
| 原始文本 | 185/185 | 3.425 秒 | 6.569 秒 | 8 |
| 带题干的单侧文档 | 159/159 | 3.094 秒 | 4.731 秒 | 1 |

这里是单请求耗时，未包含启动与加载。分开提取时，一题可能需要多次请求。7 秒仅用于对照既有时限。GLiNER2 在断网 CPU 容器中加载约 74 秒、处理 185 份文本约 120 秒。ONNX 指代推理约 184 秒。临时 Qwen 服务已停止。两份新下载的第三方大模型文件在采集后因磁盘空间紧张清除，版本与权重摘要保留。重新采集需另行取得相同权重，快照回归无需模型。

[版本回执](examples/reading-events-v1.json)保存输入摘要、模型版本、开发代码提交及报告。独立版本包 `reading-events-v1.zip` 包含 18 个文件，保存原始返回、输入、基线、语法、逐条轨迹、统计和清单。v8 原始归档单独只读保存。两份本机副本使用不同路径，不构成异地备份。Git 仅保存新合成文本、对应的语法和模型投影、汇总指标及摘要。

本地 Python 全套回归通过 3,150 项、跳过 60 项，有两条依赖弃用警告。断网容器通过 291 项，覆盖上述跳过的 52 项英语模型测试。其余 8 项涉及 Compose、OpenAI 和可选 pyBKT。本轮事件专项 131 项通过。各测试集有重叠。两份 v8 文件与同一批本地模型快照分别在 Python 哈希种子 42、97 下回放，7 个输出文件逐字节相同。从最终版本包解压后也已核验通过。该检查验证的是离线回放的确定性。

常规检查可在已安装项目开发依赖的环境执行。CI 的新步骤只使用合成快照，不需要网络推理、API 密钥或历史归档。

```powershell
python -m pip install --only-binary=:all: -r scripts/requirements-reading-multifacts.txt
$tests = Get-ChildItem scripts/tests/test_event_*.py
python -m pytest -q @($tests.FullName)
```

以下 PowerShell 命令复核本机历史版本，执行前先核对受信任回执。新目录通过随机名称隔离。回放使用已采集证据，缺失或摘要不符即退出。

```powershell
$e = Join-Path $HOME 'Documents/edu-homework-grader-evals'
$receipt = Get-Content docs/examples/reading-events-v1.json -Raw | ConvertFrom-Json
$zip = Join-Path $e 'reading-v11-semantic/reading-events-v1.zip'
$v8 = Join-Path $e 'reading-review-v8.zip'
if ((Get-FileHash $zip).Hash -ne $receipt.archive.sha256) { throw 'Bundle mismatch' }
if ((Get-FileHash $v8).Hash -ne $receipt.archive.v8_sha256) { throw 'Reference mismatch' }
$run = Join-Path $e ('event-replay-' + [guid]::NewGuid())
Expand-Archive -LiteralPath $zip -DestinationPath $run
if ((Get-FileHash "$run/manifest.json").Hash -ne $receipt.archive.manifest_sha256) { throw 'Manifest mismatch' }
$manifest = Get-Content "$run/manifest.json" -Raw | ConvertFrom-Json
foreach ($file in $manifest.files.PSObject.Properties) {
    if ((Get-FileHash -LiteralPath (Join-Path $run $file.Name)).Hash -ne $file.Value) { throw 'File mismatch' }
}
python scripts/diagnose_events.py $v8 "$run/baseline" $run "$run/syntax/trf.json" "$run/replayed"
if ($LASTEXITCODE) { throw 'Replay failed' }
if ((Get-FileHash "$run/replayed/report.json").Hash -ne $receipt.replay.report_sha256) { throw 'Report mismatch' }
foreach ($file in $receipt.study.files.PSObject.Properties) {
    if ((Get-FileHash "$run/replayed/$($file.Name)").Hash -ne $file.Value) { throw 'Trace mismatch' }
}
```

保留当前样本做开发回归。下一版优先独立标注实体到事件的跨句路径、角色类型、比较方向和分母，分别统计漏提取、错归属及证据不足。新独立盲测须另选未使用的篇章、问题和作答，冻结标准及版本后再评测。
