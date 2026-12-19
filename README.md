# Edu Homework Grader

面向英语与数学课程的作业提交、自动批改、教师复核和学生订正平台。

> 当前仓库已具备英语/数学作业闭环和教师 AI 候选题影子模式基础，但尚未完成发布环境统一全栈验收或生产上线。能力边界见 [项目状态](docs/project-status.md)，机器可读证据见 [状态证据](docs/status-evidence.json)。

## 第一阶段范围

- 学生端：查看作业、在线答题、自动保存、提交、查看反馈、订正、申请复核。
- 教师端：创建并管理本人班级、录入或导入学生名册、建题、布置作业、查看进度、处理复核、发布成绩、查看共性错误。
- 英语：客观题、单词/短语填空、限定句子填空、阅读简答辅助批改。
- 数学：数值题、表达式等价、方程解、分步骤计算。
- 暂不做：手写 OCR、英语作文自动最终评分、几何证明全自动评分、原生 App。

## 技术架构

```text
Nuxt Web（OIDC BFF + HttpOnly 会话）
            │
            ▼
 FastAPI Core API ─── processor-policy
       │       │                │
       │       └── Generator ───┘
       ▼
PostgreSQL/Redis ─── Grader Service ─── LanguageTool
                     ├─ English rules + 本地嵌入模型
                     └─ Safe Math AST + SymPy

Keycloak 提供开发 OIDC；浏览器 E2E 启动隔离 API/Nuxt 与 SQLite，使用固定测试身份和确定性替身。
```

仓库采用单体仓库结构：

```text
apps/
  api/                 核心业务 API
  web/                 学生端与教师端 Nuxt 应用
services/
  generator/           受治理的 AI 候选题 Provider 适配层
  grader/              独立批改服务
docs/                   架构、状态、路线图、运行手册与 ADR
```

## 本地启动

### Docker Compose

```bash
cp .env.example .env
docker compose up --build
```

启动后：

- Web：http://localhost:3000
- Core API：http://localhost:8000/docs
- Grader：http://localhost:8010/docs
- PostgreSQL：localhost:5432
- Redis：localhost:6379
- Keycloak（开发身份服务）：http://localhost:8080

开发身份服务会在首次启动时导入 `infra/keycloak/edu-grader-realm.json`。`.env` 中的 Keycloak
管理员凭据和演示账号仅用于本机开发；生产部署不得使用 `.env.example`、Compose 默认值或本地
Keycloak，必须由受控 Secret Manager 注入数据库凭据和 `AUDIT_HMAC_KEY`，并使用学校托管的 HTTPS OIDC
发行方。

首次启动 API 前执行迁移与管理员引导：

```bash
docker compose exec api python -m alembic -c alembic.ini upgrade head
docker compose exec api python -m edu_grader_api.bootstrap
```

可重复运行的 API 质量检查：

```bash
make api-test
make api-lint
make question-test
make verification-regression
make docs-check
```

### 受控 AI 出题候选

`POST /v1/ai-question-generation/jobs` 会基于精确的课程目标 revision、题型、数量和难度计划生成**待教师审核**候选题。请求必须带 `Idempotency-Key`；任务、attempt、候选 revision、验证运行和审核决定均可追溯。

教师工作台支持查看 `passed` / `warning` / `blocked` 证据、编辑后重新验证、拒绝、单题重新生成和原子批量接受。`blocked` 不可接受，`warning` 必须明确确认；接受后只创建 `QuestionVersion` 草稿，仍须通过原有题目测试和发布门禁。AI 没有直接发布旁路。

本地默认 `GENERATION_PROVIDER=fake`，不会访问外部模型。当前开发阶段只使用固定、已批准的 Provider/模型 ID 和唯一的 `generator-v1` Prompt；真实 M1、M2、E1、E4 Provider 验收只在 `ai-provider-acceptance` 受保护 Environment 中运行。

离线质量门禁使用 `make ai-evaluation`。生产形态的只读事实导出与显式 baseline/candidate 比较使用：

```bash
make ai-evaluation-operational \
  SPEC=/secure/path/operational-spec.json \
  OUTPUT=artifacts/ai-evaluation-operational
```

运行要求和隐私边界见 [生产事实评估运行手册](docs/operations/ai-evaluation-operational.md)。

### 不使用 Docker

Python 需要 3.12 或更高版本，Node.js 建议使用 22 LTS。

```bash
make install-python
make test

cd apps/web
npm ci
npm run dev
```

首次配置开发环境后，启用提交前质量检查：

```bash
pre-commit install
```

该钩子会在提交 Python 变更前自动运行 Ruff 修复与格式化；CI 仍会执行同一套
Ruff 校验作为最终门禁。

分别启动后端：

```bash
uvicorn edu_grader_api.main:app --app-dir apps/api/src --reload --port 8000
uvicorn edu_grader.main:app --app-dir services/grader/src --reload --port 8010
```

### 浏览器验收测试

首次运行先安装 Playwright 的 Chromium：

```bash
cd apps/web
npx playwright install chromium
npm run test:e2e
```

后续在 `apps/web` 目录运行 `npm run test:e2e` 即可。该命令会启动仅监听本机回环地址的临时 API 和 Nuxt，使用虚构的种子数据，并在结束后删除临时 SQLite 数据库。此验收测试使用固定的测试令牌，不验证生产 Keycloak 登录。学生提交、教师查看证据并复核/发布、学生申诉、教师批准订正机会均通过页面验收。

E2E 使用固定身份、确定性判卷替身和临时 SQLite；不验证真实 Keycloak 登录、真实 Provider、网络模型下载或发布环境 Grader。真实统一链路由 Issue #31 跟踪。

CI 使用与本地相同的质量门禁：`make lint`、`make test`、`make verification-regression`、`make docs-check`、`make web-install && make web-test && make web-build`，以及 `make web-e2e`。迁移回滚验证需要一个 PostgreSQL 实例，并可运行：

```bash
DATABASE_URL=postgresql+psycopg://edu_grader:change-me@localhost:5432/edu_grader \
  python -m alembic -c apps/api/alembic.ini upgrade head
DATABASE_URL=postgresql+psycopg://edu_grader:change-me@localhost:5432/edu_grader \
  python -m alembic -c apps/api/alembic.ini downgrade base
```

### 本机真实课堂联调

在已安装 Python 项目依赖（`make install-python`）、前端依赖和 Playwright Chromium 的环境中，
从仓库根目录运行以下命令。需要支持 `!override` 的 Docker Compose 及可用的本地 Docker 服务。

```bash
make web-build
python scripts/live_classroom.py
```

脚本在独立的 Compose 项目中启动 PostgreSQL、Redis、Keycloak、Grader 和 LanguageTool，
在宿主机启动 API 与 Nuxt 构建产物。仅绑定回环地址，使用虚构的教师、学生与名册。
前端使用 13000 端口，API 使用 28001，Keycloak 使用 28080，数据库和 Redis 使用 25432、26379，
Grader 和 LanguageTool 使用 18010、18011。首次运行需要构建模型和语法服务镜像。

验收包括双角色 OIDC 登录、四类题目测试发布、移动端作答、自动判卷、人工复核与成绩发布、
申诉订正，以及数据库中的模型版本和审计链校验。脚本也检查真实语法反馈和近义句排序。
默认退出时清理本次容器和数据卷。`--serve` 仅保留服务供手工联调，按 Ctrl+C 清理。
已有本地真实判卷服务时可加 `--external-grader` 复用。该流程不使用外部 AI 密钥，
真实生成模型需使用单独的验收配置，可运行 Live generator provider acceptance 工作流或下方的 Windows 本地验收。

### 用一个班级验收作业流程

1. 教师在工作台创建题目。数值题可以加载建议测试，逐项核对后运行测试、发布题目，接着在作业里选班级、题目和截止时间。
2. 学生在“我的作业”中选一份练习，切换题号、保存答案并提交。教师在“作业进度”中打开相应的成绩页。
3. 分别处理人工复核和自动评分确认。确认后刷新页面，整份答卷处理完毕才可发布。发布前学生看不到分数。批量发布只处理当前筛选结果中可发布的答卷，部分失败时请刷新并核对名单。
4. 教师发布后，学生查看总分与每题分数。满分且无评语的答卷也可申诉。学生订正后，班级统计使用最近提交，每人只计一次。
5. 从成绩页复用整份作业，或选择“创建巩固练习”带入已完成复核的答卷中至少一人未得满分的原题。检查班级并重新填写截止时间后再保存、发布。

### 从班级易错题出变式

1. 在作业的「管理成绩 → 班级易错题」中选择「AI 出变式」。M1 数值、M2 表达式、E1 精确匹配和 E4 阅读简答支持此操作。至少一名学生在最近一次已提交且整卷完成复核的答卷上未得满分，才可发起。
2. 检查原题，选择课程方案、年级和匹配的课程目标。学科、题型跟随原题。默认生成一道标准难度的题，可以调整难度和数量。手工建题通常没有绑定的课程目标，教师需核对知识点。
3. 检查候选的题干、答案、解析和验证结果。采纳后点击「核对这道草稿题」，补充测试用例，测试通过后发布题目。用「用此题组卷」带入原班级和新题，重新选择截止时间，核对后手动发布。原作业和原成绩保留。
4. 学生在「我的作业」中收到独立练习。教师可以打开新作业的成绩页继续复核，阅读简答仍须人工确认。

变式候选在采纳前执行专项校验。M1 从题干独立计算，支持四则运算和指定句式的分数、平均数、折扣、匀速运动与长方形周长。M2 支持双变量整式、正整数幂、各项均可整除的整数除法，以及限定形式的周长题。每个变量的次数上限为 10，最简答案最多 3 项。给出参数取值范围时，系统检查在该范围内边长为正且能构成图形。遇到“无法独立验算”时，请核对条件并改写为支持的形式。仅修改参考答案无法解决题干歧义。

生成多道数值变式时，系统按难度安排不同情境，优先避开与原题和近期题目相似的句式。每个已支持的知识点提供 6 种题面结构，批量较大时会在同一结构下更换情境。所有题目仍需通过原有查重。

E1 词形题应明确给出目标时态或词形。新生成的 E4 变式使用评分策略第 3 版。每个得分点提供一条原文证据和一至两种改写，比较题拆为两点并注明各自对应的人物、对象或时段。解析末行以 `Final answer: ` 开头，写出含所有证据的完整示范答案。系统会试判完整答案、改写、单点答案和反例。疑难表述可能少给分，教师仍需核对每个得分点。
旧版待采纳的变式题需重新验证，其他来源的题目和已发布的评分规则不受影响。

生成请求只需在普通出题计划里附加 `variant_source`，其中 `assignment_id` 与 `assignment_item_id` 仅用于站内核验与回溯。
服务端会重查任课权限和最新复核结果。模型接收课程数据、题干、出题要求及用于避免重复的参考题干，
不附带班级名单、答案记录或分数。题干最多 1,200 字符，补充要求最多 500 字符。
系统会拦截常见的身份信息格式，教师仍需检查自由文本。禁止在题干或要求中写入个人信息。
是否可以生成仍受现有模型审批、课程目录和租户额度约束。

第 3 版双点阅读变式还需要在原文中确认两组主体与证据的归属。旧校验记录须在采纳这类变式前重新验证。若正确配对依赖跨句推断或指代，请改写材料或证据，使每组归属明确。已发布题目不受影响。

[英语阅读语义评分离线评测](docs/reading-nli-evaluation.md) 比较了分句和本地自然语言推断模型。实验结果只供评估，线上判卷不加载实验权重。

### 学生个性化错题训练

学生首页的「我的错题」读取本人当前班级已公布的成绩，按同班同一题目版本的未满分次数、最近提交时间排序，最多显示 20 道。订正以最新一次为准，教师改分以公布结果为准。后续原题或直接变式得满分并公布后，相应错题会移出列表。

- 优先跳到教师已采纳、发布并布置的可作答变式，其次是重新布置的原题。进入作业后按正式流程提交。
- 没有可作答任务时，支持 M1、M2 第 2 版、E1 第 2 版和 E4 第 2、3 版原题试做。E1 和 E4 的第 1 版可回看原题。若同一题目版本还有待交、待复核或待公布的任务，暂停试做。阅读题得分仅供参考。
- 试做只调用站内判卷服务，不写正式答案、成绩、复核记录或掌握状态。刷新或收起会清空试做答案。推荐过程无需向出题模型发送学生信息。

### Windows 本地 OpenAI 验收

安装项目依赖到根目录 `.venv`，准备 PowerShell 7 和仅用于验收的 OpenAI 项目密钥。
在本地交互式 PowerShell 中执行第一条命令，看到提示再输入密钥。其余命令会产生真实 API 用量。
最后一条命令还需在 `localhost:18010` 运行真实 Grader，例如另开终端执行 `python scripts/live_classroom.py --serve`。

```powershell
pwsh -NoProfile -File .\scripts\set-acceptance-key.ps1
.\.venv\Scripts\python.exe -I scripts/verify_openai_windows.py
.\.venv\Scripts\python.exe -I scripts/verify_openai_windows.py --model gpt-6.2-sol --variants M1 M2 E1 E4
```

密钥通过 Windows 数据保护 API 加密存放于 `%LOCALAPPDATA%\edu-homework-grader\openai-acceptance.dpapi`。
验收脚本将合成样题发往 `https://api.openai.com/v1/responses`，默认使用 `gpt-5.4-mini-2026-03-17`，
禁止重定向，并请求 `store=false`。脚本不会修改生产配置或读取当前网关凭据。
上述最后一条命令用 `--model` 为本次验收指定模型，允许的版本见 `scripts/verify_openai_windows.py`。
不带 `--variants` 时只验证四类候选题的接口契约。变式验收逐类检查新旧题干差异、规则、参考答案评分及 E4 人工复核。
这两项检查不代表完成了生产部署或正式上线评估。验收结束后可以在 OpenAI 控制台撤销专用密钥并删除本地加密文件。

上线验证仍按[试点上线检查表](docs/pilot-checklist.md)执行。演示和回归测试请使用虚构学生资料。

## 核心 API

运行 API 后，完整且可交互的契约位于 [Core API OpenAPI](http://localhost:8000/docs)；Grader OpenAPI 位于 `http://localhost:8010/docs`。主要路由分组：

- 身份、班级、名册与监护人同意：`/v1/me`、`/v1/classes`、`/v1/admin/*`。
- 题库、版本与作业：`/v1/questions`、`/v1/question-versions/*`、`/v1/assignments`。
- 学生作答、申诉与隐私：`/v1/student/*`、`/v1/privacy-requests`。
- 教师复核、申诉和成绩发布：`/v1/review-tasks`、`/v1/review-appeals`、`/v1/review-metrics`、`/v1/assignments/{assignment_id}/results`、`/v1/assignments/*/publish-results`。
- 课程目录：教师和平台管理员可读取 `/v1/curriculum-profiles`；平台管理员通过 `/v1/admin/curriculum/*` 维护目录。
- AI 候选题：`/v1/ai-question-generation/*`、`/v1/ai-generated-questions/*`、`/v1/ai-question-validation-runs/*`。
- AI 治理：平台或租户管理员按权限管理 Generator、Provider、模型、Prompt 和课程 Profile 控制项。

## 课程目录

K–12 是平台的内部层级，不是对学生地区、学校课程或能力的推断。课程目录只保存经审核的短目标摘要、稳定代码和权威来源元数据；不复制教材、试卷或课标长文本。首批有效 Profile 为中国学前发展（2012）、中国义务教育（2022）、中国普通高中（2017/2020）与 CEFR（2020），来源和治理规则见 [AI 出题计划](docs/ai-question-generation-plan.md)。

AI 生成必须同时保存所选 `curriculum_profile_id` 与精确的 `curriculum_objective_revision_id`。`K3_4`、`K4_5`、`K5_6` 仅能选用 `learning_activity-v1`；评分题型按现行题型策略目录验证。课程目标修订是追加式的，管理员须经草稿、审核中、启用或退役的状态机维护；启用与依赖变更均写入审计账本。

课程目录是全平台参考数据，不是任一学校租户的管理资源。目录写接口要求用户同时是 `admin`，且其 OIDC subject 已配置在 `CURRICULUM_ADMIN_SUBJECTS` 白名单中；不能把普通学校管理员加入平台课程管理员列表。

## 教师班级与学生名册

教师登录后访问 `/teacher`，可创建班级、选择本人负责的班级、逐个录入学生或导入 CSV 名册。教师只能管理自己创建或被分配的班级；其他教师的班级不会出现在列表中，写入请求也会返回资源不存在。

CSV 必须为 UTF-8，并使用以下完整列头：

```text
class_code,class_name,student_school_id,student_display_name,student_under_14,guardian_consent_status,guardian_consent_notice_version,guardian_consent_evidence_reference
```

`class_code` 与 `class_name` 必须和教师在页面中选中的班级一致。14 岁以下学生必须填写有效的监护人同意状态；当状态为 `granted` 时，还必须填写通知版本和不含敏感个人信息的同意凭据引用。

## 题目版本与发布门禁

教师使用 `POST /v1/questions` 创建租户内题目和第一个草稿版本。新建题目的默认策略为 `M1@1`、`M2@2`、`E1@2`、`E2@1`、`E3@1` 和 `E4@2`；`E4@1` 只保留历史兼容，不能用于新题。API 会在保存前返回带 JSON Pointer 的 422 校验错误。

发布前，为草稿添加 `correct`、`incorrect`、`empty` 和 `boundary` 测试用例，并调用 `POST /v1/question-versions/{version_id}/test-runs`。只有同一草稿最近一次完整测试通过，`POST /v1/question-versions/{version_id}/publish` 才会成功；已发布版本须通过 `POST /v1/questions/{question_id}/versions` 创建后继草稿，不能原地修改。

迁移 `0033_question_test_inputs` 将每次测试绑定到当时的题干、规则和测试用例。修改这些内容后需重新测试。升级前没有输入摘要的草稿也需重测，已发布的版本保持原样。

首次部署或升级后执行：

```bash
docker compose exec api python -m alembic -c alembic.ini upgrade head
```

当前 HTTP Grader 适配器已接入 M1 和 M2@2（受限 MathJSON）；M2@1 保留原有兼容策略。每次测试运行和发布都会保留版本、规则、批改器版本及结果记录。

英语 E4 使用 `sentence-transformers/all-MiniLM-L6-v2`（Apache-2.0），固定为提交 `1110a243fdf4706b3f48f1d95db1a4f5529b4d41` 和 tree digest `sha256:84714cdabb16d132cbe6e1a4cbd21167abd09eccbdaf69dd053136ae68cc7c17`。Grader 镜像构建时下载并校验该制品；运行时以 `local_files_only=True` 加载，绝不联网下载。升级必须同时更新 revision、digest、校准样例和部署验证。

数学表达式接口只接受受控 JSON AST，不接受未经清洗的 Python、LaTeX 或 SymPy 字符串。当前实现对节点类型、变量、深度、节点数、数字长度和指数范围做白名单限制。学生端以 MathLive 同时保存展示用 LaTeX 和 MathJSON，服务端再次验证并只将规范化 AST 交给隔离 Worker。超时或资源耗尽进入教师复核，绝不自动判零。

## 质量门槛

- 确定性题型错误放行率目标不高于 0.5%，最终阈值须由教师黄金集校准。
- 批改器异常不得默认判零分，必须进入人工复核。
- 每次评分保存题目版本、规则版本和批改器版本。
- 所有教师改分记录原分、改后分和理由。
- 学生正式提交使用幂等键，答案保存使用乐观锁。
- AI 未经教师审核发布率必须保持为 0%。
- 试点数据处理字段、访问角色和保存期限见 [数据清单](docs/data-inventory.md)。

## 下一步

见 [项目状态](docs/project-status.md)、[机器可读状态证据](docs/status-evidence.json)、[文档索引](docs/README.md)、[试点上线检查表](docs/pilot-checklist.md)、[生产 CD 运维手册](docs/production-cd.md) 和 [路线图](docs/roadmap.md)。

## 学生作答本地保存

学生作答页把草稿和待同步操作保存在浏览器 IndexedDB 中；断网时继续保存，恢复网络后尝试同步。发生版本冲突时保留本地与服务端答案，必须由学生处理，绝不静默覆盖。

Nuxt 通过 OIDC Authorization Code + PKCE 建立服务端 BFF 会话。访问令牌只保存在加密、HttpOnly 会话中；浏览器代码不读取令牌，Core API 调用经 `/api/core/*` 代理并使用 CSRF 保护。正式提交在本地队列清空后携带持久化的 `Idempotency-Key`，网络重试不会重复提交。
