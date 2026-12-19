# 英语阅读复核中的语义证据

## 使用边界

`reading-evidence-v3` 是 E4 第 3 版教师复核的可选响应。学生试做和正式判卷不调用语义复核。系统不自动记分，不代填理由，也不产生学习事件。只有教师最终决定并公布的成绩才能进入已有学习证据流程。

Core 仍按原有权限核对教师、学生数据处理限制、来源 AI 许可及内容版本。内部请求沿用 `reading-evidence-v2`。未启用附加模型时，Grader 继续返回 v2。可选语义复核只允许同一网络命名空间的 IPv4 回环地址，关闭 HTTP 代理及重定向。真实作答不能发送到外部模型服务。官方 API 的隔离实验只接受预登记摘要的合成样本，运行中的应用不会调用该脚本。

## 如何阅读核对结果

每个评分点都经过语义核对，包括在 v2 中已匹配原文短语且没有提示的点。模型每次只接收同一道题的编号原文、题干、各点评分依据和一份作答。旧风险、暂分、历史成绩、学生身份、其他作答和期望标签均不进入提示词。

模型按主体、动作、对象、事实关系和数量五项返回对齐、冲突、未知或无关，并选择 1 至 3 个原文编号。程序推导核对状态。任何冲突都提示核对语境，缺少必要信息或全部无关则提示证据不足，以上两种情况都保留旧风险。只有没有冲突或未知且至少有一项对齐时才可复查旧提示。即使模型给出支持意见，明确否定、数值或单位冲突、人员互换、缺少双点归属等保护仍可保留原提示。保护是保守规则，仍可能漏报或误拦，尤其是单位换算、复杂指代和多重否定。

Grader 校验评分点顺序、引用编号和原文锚点。它使用原始 Unicode 码点返回左闭右开的位置。两个点分别作答时优先引用可唯一归属的原始分句，无法分离时保留整份作答。Core 再次检查字段、边界、证据顺序、锚点和风险变更，从自己的原始快照切片。模型无权提供要显示的自由文本。教师可以对照原文和作答核实语义，定位有效并不能证明语义判断正确。

## 启用本地实验

先准备[固定的阅读模型与句法管线](reading-nli-evaluation.md)，同步使用支持 v3 的 Grader、Core 和教师端。保留原有教师辅助开关与模型目录，仅在隔离 Grader 进程中额外设置 `READING_REVIEW_LOCAL_PORT`，取值为 1024 至 65535。端口为空或格式错误时不启用。删除该变量并重启可恢复 v2。

本次实验使用 [llama.cpp](https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md) 的本机结构化输出和 [Qwen3-4B Q4_K_M](https://huggingface.co/Qwen/Qwen3-4B-GGUF/tree/bc640142c66e1fdd12af0bd68f40445458f3869b)。下载的模型 SHA-256 为 `7485fe6f11af29433bc51cab58009521f205840f5b4ae3a32fa7f92e8534fdf5`，验收使用 llama.cpp b13525。可在隔离的开发环境启动已校验的本地权重。

```sh
llama-server -m Qwen3-4B-Q4_K_M.gguf --host 127.0.0.1 --port 18431 --alias reading-review --offline --reasoning off --no-webui -c 8192 -np 1
```

服务须在同一主机的隔离环境或共享网络命名空间内，限制访问并禁用内容日志。回环地址不提供身份认证，不能把任意第三方代理绑定为该端口。不得公开端口。模型加载速度、上下文限制和推理时延需在目标设备另行检查。

语义请求最长等待 7 秒，网络单次读写限时 6 秒。仅分析不超过 600 个码点的作答、1200 个码点的题干和 6000 个码点的阅读材料。最多 60 段，每段不超过 600 个码点。超限、缺少可定位锚点、推理超时、引用越界或模型输出异常时，整份复核回退到 v2 原始风险。其他依赖故障仍按原有策略提示人工复核。

## 合成数据配对评测

在已安装项目依赖且配置固定模型的隔离环境，从仓库根目录执行下列命令。第一步需启用本地 NLI 与句法解析，清除可选复核端口，将 `services/grader/src` 放入 Python 模块路径。Windows 官方验收使用本机已保存的验收凭据，调用会产生 API 费用。仅在明确选择 `--official` 时访问 [OpenAI Responses API](https://developers.openai.com/api/docs/guides/structured-outputs/)，使用固定快照并关闭存储。不要把密钥、实际学生作答或生产配置放入评测目录。

```sh
python services/grader/scripts/record_reading_evidence.py sealed.json baseline.json
python scripts/verify_reading_semantics.py sealed.json baseline.json local --local-port 18431
python scripts/verify_reading_semantics.py sealed.json baseline.json official --official
python scripts/summarize_reading_semantics.py sealed.json baseline.json local official summary.json
```

评测使用专门登记的 24 道合成题。输入和结果随评测包单独保存。每份作答对应一个独立请求，没有批内答案对照。成功或无效的模型结果按样本缓存，传输中断时重复命令只对未保存的请求发起调用。不同模型版本和配置应使用独立空目录。缓存比对请求内容，不能证明服务本身的权重身份。

汇总脚本重放每条响应并核对 Core 摘录。模型单独判读按有效的支持点统计，未获得有效证据时记作没有判断并计入总样本。混合方案按可展示的无风险点统计，模型失败时保留 v2。完整一致要求包含正确的评分点集合，半分需要匹配指定评分点。关系错答和零分错答有任意无风险点即记为漏报。这些统计只评价提示，没有测量真实学生的学习效果或教师最终评分准确率。
