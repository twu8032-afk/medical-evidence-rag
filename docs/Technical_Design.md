# 技术方案：药品说明书与临床指南证据检索助手

## 1. 设计原则

本方案支撑 [PRD](PRD.md) 的 MVP 和后续迭代。优先保证资料版本可追溯、证据可核验、流程可复现、质量可测量；不以堆叠框架作为生产化证明。

推荐先使用 Python 模块化单体完成核心闭环，前端使用 Vue 3。这样文档处理、检索、评测和 API 可以共享数据模型与测试，个人项目也能把重心放在 RAG 质量上。

若目标岗位明确强调 Java 企业后端能力，可在核心指标稳定后拆出 Spring Boot 网关，承接认证、权限和审计；Python 服务继续负责导入、检索、重排与生成。服务边界需要有 OpenAPI 契约和贯穿请求的 trace ID，不能只为展示技术栈增加复杂度。

## 2. MVP 技术选型

| 领域 | 推荐选型 | 选择理由 |
| --- | --- | --- |
| API 与领域逻辑 | Python、FastAPI、Pydantic | AI 生态成熟，支持异步 API 和明确数据校验 |
| 前端 | Vue 3、TypeScript、Vite | 适合实现检索、引用查看和资料管理流程 |
| 数据库与检索 | PostgreSQL、pgvector、全文检索 | 元数据、事务、关键词检索、向量检索和过滤可统一管理 |
| 文档解析 | PyMuPDF 或 Docling，必要时 OCR | 尽可能保留 PDF 页码、结构和表格信息 |
| 模型调用 | 可配置的 Embedding、生成与重排序适配层 | 记录模型版本、参数和成本，避免单一供应商锁定 |
| 部署 | Docker Compose | 支持一键启动和可复现演示 |
| 可观测性 | 结构化日志、OpenTelemetry | 定位检索、重排和生成阶段的耗时与异常 |
| 测试 | pytest、HTTPX、Playwright | 覆盖单元、API 集成和关键浏览器流程 |

LangChain 或 LangGraph 可以谨慎用于模型编排，但核心数据模型、检索 SQL、引用映射和安全策略应保留为清晰的项目代码。MVP 不需要多智能体或复杂工作流。

## 3. 总体架构与数据流

```text
Vue 3 Client
      |
FastAPI Application
  |       |        |
Query   Ingestion  Evaluation
  |       |        |
PostgreSQL + pgvector + full-text search
  |
Source document file storage
```

导入流程：资料登记 -> 文件校验 -> 解析/OCR -> 结构化清洗 -> 分块 -> 向量化 -> 索引发布。

查询流程：输入校验与安全分类 -> 元数据过滤 -> 召回 -> 可选重排 -> 证据充分性判断 -> 带引用生成 -> 引用校验 -> 返回答案、证据和请求追踪信息。

## 4. 数据与版本模型

| 实体 | 关键字段 |
| --- | --- |
| SourceDocument | 标题、机构、资料类型、来源 URL、文件哈希、授权说明 |
| DocumentVersion | 文档版本、生效日期、发布日期、解析器版本、状态 |
| Section | 章节路径、页码范围、表格/正文类型、原始文本 |
| Chunk | section_id、序号、token 数、文本、向量、全文索引字段 |
| IngestionJob | 输入、状态、错误、开始/结束时间、索引版本 |
| EvaluationCase | 问题、标准答案、可接受证据、答案类型、标注版本 |
| QueryAudit | 请求 ID、模型版本、检索配置、耗时、成本、结果状态 |

分块应优先尊重标题、段落和表格边界，再以 token 上限兜底。初始基线可以采用 500 至 800 token、100 token overlap，但参数必须配置化，并记录到索引版本。每个 Chunk 必须能定位回原始资料的页码和章节。

资料更新不得静默覆盖。新文件作为独立的 DocumentVersion 导入，校验完成后才发布为可检索版本；查询结果必须显示版本和生效日期。

## 5. RAG 策略

### 5.1 MVP 基线

MVP 采用向量召回和严格的元数据过滤。证据检索 API 与带引用问答 API 应独立设计，使检索问题和生成问题能够分别观测与调试。

### 5.2 检索质量演进

在固定黄金集上按顺序比较：

1. 向量检索基线。
2. PostgreSQL 全文关键词检索。
3. Reciprocal Rank Fusion (RRF) 融合。
4. Cross-Encoder 重排序。

每次实验记录模型、分块参数、top-k、过滤条件、Recall@K、MRR、正确来源命中率、P50/P95 延迟与单请求成本。只有质量收益明确且成本可接受的组件才能进入默认查询链路。

### 5.3 回答与引用约束

- 生成模型仅接收已选证据和稳定 citation ID。
- 无法映射到证据的关键主张不得输出。
- 生成后执行引用校验，验证片段是否支持相应主张。
- 证据充分性低于阈值时，返回受控拒答，不使用模型常识补全。
- 来源冲突时，按来源和版本返回分组证据，不输出武断的统一结论。
- 个体化诊疗等范围外请求在检索前由安全策略拦截并记录。

## 6. API 草案

| 方法 | 路径 | 用途 |
| --- | --- | --- |
| POST | /api/documents | 创建资料导入任务 |
| GET | /api/ingestions/{id} | 查询解析和索引状态 |
| GET | /api/evidence/search | 返回证据片段及元数据 |
| POST | /api/answers | 返回带引用答案及拒答/冲突状态 |
| GET | /api/documents/{id}/versions | 查询资料版本 |
| GET | /api/citations/{id} | 获取引用原文和上下文 |
| POST | /api/evaluations/run | 在受控环境中执行评测 |

响应需包含 `request_id`、`index_version`、模型版本和检索配置版本。浏览器和后端日志通过同一 `request_id` 关联一次完整请求。

## 7. 可观测性、隐私与部署

- 为每次导入和查询记录请求标识、索引版本、模型配置、各阶段耗时、调用成本和失败原因。
- 演示环境不得使用真实患者数据。调用外部模型前，要评估资料外发、区域、保留策略与供应商风险。
- 使用 Docker Compose 启动应用、PostgreSQL 和必要的本地依赖，保证他人可以在干净环境复现项目。
