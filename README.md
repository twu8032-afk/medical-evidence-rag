# medical-evidence-rag

## Demo

60 秒无旁白演示：[播放演示视频](https://github.com/twu8032-afk/medical-evidence-rag/issues/1#issue-6828509271)

### AI 受控生成：引用定位与原文核对

![生成结论可追溯至原文](docs/assets/screenshot-ai-evidence-jump.png)

*生成结论可追溯至原文*

### 安全边界：个体化剂量拒答

![超出范围时明确拒答](docs/assets/screenshot-scope-guard.png)

*超出范围时明确拒答*

## 1. 项目介绍

`medical-evidence-rag` 是一个基于 OpenFDA 药品说明书的证据检索与受控生成助手，用于展示医疗资料核对场景中的可追溯 RAG 工程实践。

- 技术栈：Python、FastAPI、Vue 3、TypeScript、PostgreSQL、pgvector、SQLAlchemy、Docker Compose。
- 当前受控资料范围：5 条已授权 OpenFDA 药品说明书记录，共 264 个可追溯 Chunks。
- 当前展示药品：ARTHROTEC、bupropion、PACLITAXEL、Bleomycin、Amikacin Sulfate。
- 每段证据保留来源、版本、章节、有效日期与 `citation_id`，检索结果仅面向已发布资料。
- 项目不是临床验证系统，不提供诊断、处方、个体化剂量或治疗决策建议。

资料使用范围以受控试点清单为准，不批量扩展 OpenFDA 快照，不把未授权资料送入生成上下文。前端默认使用可观察的关键词检索策略，生成只消费当前请求筛选后的证据。

项目的重点是工程边界而非医疗结论：来源版本可追溯、失败路径可解释、外部调用可审计，并在证据不足时明确停止回答。

## 2. 核心功能

### 确定性证据摘要

`POST /api/answers`

这条默认路径不调用生成模型，输出由确定性证据摘要器构造：

1. 先进行范围安全分类，拦截个体化诊疗、处方、紧急分诊等越界请求。
2. 对已发布 OpenFDA 资料进行证据检索，并按文档、版本与章节意图去重、筛选。
3. 对每条展示 Claim 的 Citation 做当前检索结果成员校验。
4. 返回确定性证据摘要、可展开的来源上下文，或 `insufficient_evidence`、`out_of_scope` 等受控状态。

确定性路径的回答与生成路径使用独立响应类型，保留既有 `POST /api/answers` 行为和前端兼容性。

### AI 受控生成

`POST /api/answers/generate`

生成路径复用前述安全分类与 RAG 检索链，只将筛选后的授权证据传入生成器：

1. 使用本地固定 Revision 的 Qwen3.5 Tokenizer，对完整消息应用官方 Chat Template 计数。
2. 在 Token 上限、固定安全 Buffer、Thinking Policy、冻结价格和预算预留全部通过后，才可调用 SiliconFlow。
3. 通过 `GenerationValidator` 校验 JSON 结构、Citation allowlist、章节边界与医疗安全约束。
4. 记录请求审计、Usage 与预算结算；证据不足时返回 insufficient_evidence；组件不可用或生成校验失败时返回受控错误响应，不回退到无证据生成。

生成路由复用 `EvidenceAnswerRequest` 作为输入；成功响应呈现 `answered` 或 `insufficient_evidence` 状态、Claims、Limitations 及已校验引用对应的只读证据摘录，不向浏览器暴露 Prompt 或思维链内容。

## 3. 系统架构图

```mermaid
flowchart TB
    UI["Vue 3 工作台"]

    UI --> D["POST /api/answers"]
    UI --> G["POST /api/answers/generate"]

    subgraph API["FastAPI 后端"]
        direction TB

        D --> DS["Deterministic Answer Service"]

        G --> GUARD["Generation Availability Guard"]
        GUARD --> GS["Generation Answer Service"]

        DS --> SCOPE["Scope Classification"]
        GS --> SCOPE

        SCOPE --> RETRIEVAL["Evidence Retrieval"]
        RETRIEVAL --> FILTER["Evidence Filtering<br/>Deduplication / Version Conflict / Chapter Filtering"]

        FILTER --> COMPOSER["Deterministic Answer Composer"]
        COMPOSER --> CITATION["Citation Validation"]
        CITATION --> D_RESULT["EvidenceAnswerResponse"]

        FILTER --> REQUEST["GenerationRequest<br/>Authorized Evidence Only"]

        subgraph GEN["Controlled Grounded Generation"]
            direction TB

            REQUEST --> ORCHESTRATOR["Generation Orchestrator"]

            ORCHESTRATOR --> TOKENIZER["Qwen3.5 Local Tokenizer<br/>Official Chat Template / +32 Buffer"]

            TOKENIZER --> BUDGET["Budget Control<br/>Token Limit / Pricing / Reservation"]

            BUDGET --> PROVIDER["SiliconFlow Provider<br/>Thinking Disabled"]

            PROVIDER --> VALIDATOR["GenerationValidator<br/>JSON / Citation / Chapter / Safety"]

            VALIDATOR --> G_RESULT["GenerationResponse<br/>answered / insufficient_evidence"]

            PROVIDER -.->|"Provider Response / Usage / Request ID"| ORCHESTRATOR
        end
    end

    subgraph DB["PostgreSQL + pgvector"]
        EVIDENCE[("Published OpenFDA Evidence<br/>Chunks / Source Versions")]
        AUDIT[("QueryAudit")]
        LEDGER[("GenerationCall + Budget Ledger<br/>Reservation / Dispatch / Settlement")]
    end

    EVIDENCE --> RETRIEVAL

    DS -.-> AUDIT
    GS -.-> AUDIT

    ORCHESTRATOR -.->|"Reservation / Dispatch / Settlement"| LEDGER

    D_RESULT --> UI
    G_RESULT --> UI

    SCOPE -.-> OUT_SCOPE["Out of Scope"]
    FILTER -.-> NO_EVIDENCE["Insufficient Evidence"]
    BUDGET -.-> REJECT["Budget / Token Rejection"]
    VALIDATOR -.-> INVALID["Validation Failure"]

    OUT_SCOPE --> UI
    NO_EVIDENCE --> UI
    REJECT --> UI
    INVALID --> UI
```

图中两条路由共用范围分类、检索、去重和章节筛选；确定性路径与生成路径保持独立，后者增加离线分词、预算、Provider 与输出校验关卡。

`QueryAudit` 为一次用户请求建立审计关联；Generation 的 Reservation、Dispatch、Settlement 由 `GenerationCall` 与预算账本闭环记录。生成组件仅在开关、独立密钥和本地工件均通过检查时装配。

## 4. 工程亮点与实测数据

- 离线 Tokenizer 在调用前完成固定 Revision、8 个工件 SHA256 与 Chat Template 校验；Thinking 在生产请求中强制关闭。
- PostgreSQL 事务内完成预算预留与结算；无法确认账单时保留 `billing_unknown`，等待人工对账而非错误释放预算。
- Claim Citation 必须来自当前检索证据 allowlist，并受章节意图约束；证据不足或校验失败时受控拒答。
- 请求审计保留必要的关联标识和数值 Usage；不持久化 Prompt、原文证据、回答正文或 `reasoning_content`。
- Generation 默认不可用且 fail-closed；初始化或工件校验失败时，生成路由返回受控 503，不影响确定性路径。

| 项目 | 实测结果 |
| --- | --- |
| OpenFDA 受控记录 | 5 条 |
| 可追溯 Chunks | 264 |
| Qwen3.5 Tokenizer | 固定 Revision，本地 8 工件校验 |
| 输入 Token 上限 | 8000，附加 32 Buffer |
| Thinking | 固定关闭 |
| 最大输出 | 1000 Tokens |
| 单次预算上限 | 5000 micro USD |
| PostgreSQL 预算事务测试 | 27 passed |
| API 真实落库集成测试 | 1 passed |
| Generation 后端与路由定向测试 | 76 passed |
| Vue 3 前端交互与降级测试 | 18 passed |
| 真实模型请求 | 5 次 |
| JSON Validator | 5/5 通过 |
| answered + Citation | 3/5 |

五次受控真实模型请求中，3 条返回 `answered` 且 Citation 校验通过，2 条返回合法的 `insufficient_evidence`。五次服务端 `prompt_tokens` 相对本地计数的差异均为 `+2`。

五次本地预算结算合计为 `2911 micro USD`（`$0.002911`）。该金额按服务端 Usage 与冻结 `PricingSnapshot` 计算，是本地结算结果，未通过官方账单 API 做独立核验。

## 5. 快速启动

### 默认确定性证据摘要

在 PowerShell 中从仓库根目录执行：

```powershell
if (-not (Test-Path .\.env)) {
    Copy-Item .\.env.example .\.env
} else {
    Write-Host ".env 已存在，保留现有配置。"
}
docker compose up -d --build
```

Compose 中 API 会在启动前执行 Alembic 迁移。启动后访问：

- 前端工作台：`http://localhost:5173`
- FastAPI 文档：`http://localhost:8000/docs`

默认配置为 `GENERATION_ENABLED=false`，因此只有确定性证据摘要可用，生成组件不会初始化。

若只体验默认路径，无需提供 Generation API Key 或本地 Qwen3.5 工件目录。

### 受控启用 Generation

仅在完成本地工件与调用授权检查后，于本机 `.env` 设置独立的 Generation 配置：

```text
GENERATION_ENABLED=true
GENERATION_API_KEY=<独立的 Generation API Key>
GENERATION_TOKENIZER_ARTIFACT_HOST_DIR=<本地已批准的 Qwen3.5 八工件目录>
```

随后重建相关容器：

```powershell
docker compose up -d --build --force-recreate api
```

Docker Compose 环境变量插值存在优先级，当前 PowerShell 会话中的同名环境变量可能覆盖 .env。如需使用 .env 中的配置，应先检查并清除不需要的会话级变量。

`GENERATION_API_KEY` 不应提交到仓库，也不应与 Embedding 密钥复用。Compose 会把本地分词器目录以只读方式挂载到 API 容器；Generation 开启时必须具备完整、已校验的本地 Tokenizer 工件，运行时不会自动下载。

若本地工件缺失、校验失败或 Generation 初始化失败，应用仍会启动，确定性证据摘要保持可用，而生成路由会返回受控不可用状态。

当前受控资料为英文 OpenFDA 标签，支持常见中文核对意图与英文关键词检索（建议聚焦单个药品与具体章节）；未命中原文将触发受控拒答。

本项目 Docker Compose 配置用于本地开发和演示，不应直接作为公网生产部署配置。部署到其他网络环境前，应限制服务端口暴露范围、更换默认凭据，并配置 API 身份认证及访问频率限制。

