# medical-evidence-rag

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
4. 记录请求审计、Usage 与预算结算；证据不足、组件不可用或校验失败时返回受控拒答，不回退为编造答案。

生成路由复用 `EvidenceAnswerRequest` 作为输入；成功响应只呈现 `answered` 或 `insufficient_evidence` 状态、Claims 与 Limitations，不向浏览器暴露 Prompt、原始证据或思维链内容。

## 3. 系统架构图

```mermaid
flowchart LR
    UI[Vue 3 工作台]
    UI --> D[POST /api/answers]
    UI --> G[POST /api/answers/generate]

    D --> Shared[范围分类与证据检索<br/>去重、文档与章节筛选]
    G --> Shared
    Shared --> Evidence[(PostgreSQL + pgvector<br/>已发布证据)]

    Shared --> Composer[确定性证据摘要器<br/>Citation 校验]
    Composer --> DResult[确定性回答与证据展示]

    Shared --> Request[GenerationRequest<br/>仅含授权证据]
    Request --> Tokenizer[Qwen3.5 本地 Tokenizer<br/>8 工件 SHA256 校验]
    Tokenizer --> Budget[预算预留与 Dispatch]
    Budget --> Provider[SiliconFlow Provider<br/>Thinking 固定关闭]
    Provider --> Validator[GenerationValidator]
    Validator --> GResult[AI 受控生成结果]

    D --> Audit[(PostgreSQL QueryAudit)]
    G --> Audit
    Budget --> Ledger[(PostgreSQL 预算账本<br/>GenerationCall)]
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
| Vue 3 前端交互与降级测试 | 16 passed |
| 真实模型请求 | 5 次 |
| JSON Validator | 5/5 通过 |
| answered + Citation | 3/5 |

五次受控真实模型请求中，3 条返回 `answered` 且 Citation 校验通过，2 条返回合法的 `insufficient_evidence`。五次服务端 `prompt_tokens` 相对本地计数的差异均为 `+2`。

五次本地预算结算合计为 `2911 micro USD`（`$0.002911`）。该金额按服务端 Usage 与冻结 `PricingSnapshot` 计算，是本地结算结果，未通过官方账单 API 做独立核验。

## 5. 快速启动

### 默认确定性证据摘要

在 PowerShell 中从仓库根目录执行：

```powershell
Copy-Item .env.example .env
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
docker compose up -d --build --force-recreate
```

`GENERATION_API_KEY` 不应提交到仓库，也不应与 Embedding 密钥复用。Compose 会把本地分词器目录以只读方式挂载到 API 容器；Generation 开启时必须具备完整、已校验的本地 Tokenizer 工件，运行时不会自动下载。

若本地工件缺失、校验失败或 Generation 初始化失败，应用仍会启动，确定性证据摘要保持可用，而生成路由会返回受控不可用状态。

当前受控资料为英文 OpenFDA 标签，体验时建议使用内置演示场景或英文关键词；未命中原文将触发受控拒答。
