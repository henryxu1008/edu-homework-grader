# 阅读复核离线评测归档

在评测进程停止写入、生成 `summary14.json` 后，使用 `scripts/archive_reading_review.py` 保存一次完整的合成盲测。创建和校验都在本地重放已保存的预测，不请求模型、不下载权重、不读生产库。重放使用当前检出的规则及依赖，建议保留评测所用的 Git 提交和 Python 环境。

## 创建与复核

以下示例使用 Windows PowerShell、仓库根目录下已配置的 Python 3.12+ 评测虚拟环境和支持硬链接的本地文件系统。先将两个示例目录换成实际的评测目录和独立归档目录。归档目录应位于仓库之外，限制为获准接触盲测集的人员可读。

```powershell
$env:PYTHONPATH = 'apps/api/src;services/grader/src;packages/processor-policy/src'
$python = '.\.venv\Scripts\python.exe'
$run = 'D:\synthetic-review\run-v7'
$vault = 'D:\synthetic-review\vault'
$modelSha = '500a8806e85ee9c83f3ae08420295592451379b4f8cf2d0f41c15dffeb6b81f0'

$receipt = & $python scripts/archive_reading_review.py create $run $vault --version v7 --local-sha256 $modelSha
if ($LASTEXITCODE -ne 0) { throw '归档创建失败' }
$receipt
$sha, $file = $receipt -split '\s+', 2
& $python scripts/archive_reading_review.py verify (Join-Path $vault $file) --sha256 $sha
if ($LASTEXITCODE -ne 0) { throw '归档校验失败' }
```

创建成功后输出整包 SHA-256 和文件名 `reading-review-v7.zip`。把这条回执保存在独立可信的位置，并另存一份 ZIP 备份。校验成功输出版本、Git 提交、题集和本地模型摘要、答卷数及预测状态分布。后续同一题集重跑可用 `v7-r2`，换新题集可用 `v8`。同一目录中的同名版本即使遇到并发写入也不会被命令覆盖。

## 归档内容

只读取以下固定相对路径。其他文件包括服务日志、密钥文件、模型权重、图表及范围外的预测文件都不会被收录。

| 相对路径 | 校验规则 |
| --- | --- |
| `sealed.json` | 原始字节 SHA-256 必须在 `verify_reading_semantics.py` 注册，题目和标注按相应版本校验。 |
| `version.txt` | 评测代码的完整 40 位小写 Git 提交号。 |
| `protocol.md`、`label-audit.md` | 两份审核过的 UTF-8 文档，每份最多 1 MiB。 |
| `models.json` | 仅含 `official`、`local`、`local_sha256`、`llama_cpp`、`local_quantization`、`prompt_version`、`baseline`、`fixture_sha256` 八个非空字符串。官方模型、提示版本、题集与本地模型摘要必须匹配。 |
| `output/baseline.json` | 由 `record_reading_evidence.py` 生成的 v2 证据、耗时、题集摘要和嵌入模型元数据。 |
| `output/official/{i:03d}.json`、`output/14b/{i:03d}.json` | 从零开始编号，至少三位，超过 999 后继续递增。只允许当前运行器的结构化预测字段。 |
| `summary14.json` | 必须与 `summarize_reading_semantics.py` 对归档内容复算出的完整 JSON 一致，包括逐答卷结果、耗时和用量。 |

脚本在 ZIP 内生成 `manifest.json`，包含版本信息和每个归档成员的 SHA-256。校验时在内存中只读重放，不会将 ZIP 解压到磁盘。每份有效输入都要有双方的预测记录，超时也要保留记录。仅当实际复算判定为 `unavailable_reference` 时可以缺文件，此时同编号的遗留预测会导致归档失败。模型别名、请求键、本地模型摘要和成功预测的证据都按现有重放逻辑核验。

## 损坏恢复与限制

如果校验失败，保留原包。将独立备份按原文件名放入新目录，用先前保存的整包摘要再次执行 `verify`。若字节摘要一致但重放失败，先核对评测时使用的代码和依赖。校验可发现损坏，无法修复已丢失的字节。不要用受损文件重新计算的摘要代替原始回执。

归档包含合成题、答案和标签，明文 ZIP 应按盲测材料管理。固定文件名单、结构校验及常见凭据和个人标识检测只能降低误收风险，尤其要人工确认两份 Markdown 和模型说明不含真实学生文本、配置、日志或凭据。Git 版本和运行时型号由操作者提供，工具不读取权重验证其实际加载情况。独立摘要用于发现文件改动，无法防止有权同时改写 ZIP 和回执的人伪造两者。

## 区分检索遗漏、选句遗漏和误拦

有逐点评注的评测可从已验证的 ZIP 重新生成诊断文件。以下命令沿用上面的目录和回执变量。

```powershell
& $python scripts/audit_reading_paths.py (Join-Path $vault $file) --sha256 $sha |
    Set-Content -Encoding utf8 (Join-Path $run 'reachability.json')
if ($LASTEXITCODE -ne 0) { throw '候选路径复算失败' }
```

`paths` 下的分母为标准与正确改写中需要多句证据的评分点。每个点只与自己的候选集和必要句比较。按题组、句数和作答类别分列，同一评分点可以进入多张分表。

- `reachable` 表示至少有一项能覆盖必要句，允许多引。仅计列举出的选项，未提供选项时以 `no_options` 单列，不能解释成自由选句的上限。`exact_possible` 表示能恰好匹配。
- `first_complete` 表示首选已覆盖。`forced_complete` 表示非空的候选集中每项都覆盖，尚需模型成功返回有效结构。`voluntary_complete` 只计实际引全、同时存在不完整选项的点。
- `added_to_first` 和 `lost_from_first` 分别记录模型相对首选补全和损失的点。缺失或回退也可能造成损失。`missed_reachable` 包含所有能引全却未引全的点。`accepted_incomplete` 包含混合方案保留但引文不足的点，含回退。
- `safeguards` 按整份作答统计。有效回答中对照语义判定与混合判定的正确性。无有效判定的回退另计。`paraphrase_risks_by_answer` 仅统计语义全对、混合丢分的正确改写，按每种残留提示每份至多一次统计，同一回答可有多种提示。残留提示不能直接归因于某一条代码。
