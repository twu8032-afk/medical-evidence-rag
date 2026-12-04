# Generation Authorization v1

> 本文件是 `medical-evidence-rag` 项目的受控生成授权记录。它授权在列明的范围内设计和实现 LLM 生成能力；**不代表本文件创建时已经启用真实 API 调用**。

## 1. 授权状态

| 项目 | 值 |
|---|---|
| Authorization ID | `generation-authorization-v1` |
| Version | `1.0` |
| Decision date | `2026-12-01` (Asia/Singapore) |
| Decision | `APPROVED_FOR_IMPLEMENTATION` |
| Runtime status | `DISABLED_PENDING_PRECALL_CHECKS` |
| Generation enabled | `false` |
| Approved by | 项目所有者在本次对话中的明确批准 |
| Purpose | 受控 OpenFDA 药品标签证据核对；不是诊断、处方或治疗建议 |

**解释：** 已批准 Provider、Model、限定数据外发范围和预算边界，可据此开展授权文档、配置设计、Prompt/Schema、Mock、校验器和测试实现。真实外部请求必须等到第 10 节全部前置检查通过，并由项目所有者另行明确开启真实调用后才能执行。

## 2. Provider 与 Model

| 配置 | 授权值 |
|---|---|
| Provider | `siliconflow` |
| Model | `Qwen/Qwen3.5-35B-A3B` |
| API base URL | `https://api.siliconflow.cn/v1` |
| Chat Completions endpoint | `POST /chat/completions` |
| Authentication | 独立的 `GENERATION_API_KEY` 环境变量；不得复用或覆盖 `EMBEDDING_API_KEY` |
| Response mode | 非流式；JSON Mode；应用端使用 Pydantic 校验 |
| Generation count | `n=1` |

Model directory checked on 2026-12-01 reports the model as Available, Serverless-supported, JSON Mode-supported, and Structured Outputs-not-supported. It lists standard input price at USD 0.24 / million tokens and output price at USD 1.80 / million tokens. These values must be rechecked immediately before the first paid request because model availability, prices and capabilities can change.

## 3. Authorized data scope

### 3.1 In-scope sources

Only the five records in the existing authorized OpenFDA controlled pilot are in scope:

- ARTHROTEC
- bupropion
- PACLITAXEL
- Bleomycin
- Amikacin Sulfate

At runtime, authorization must be verified against the repository's controlled pilot manifest (`docs/source-pilots/openfda-controlled-pilot-v1.json`) and the exact published source/document version. Drug-name string matching alone is not sufficient authorization.

### 3.2 Permitted outbound payload

Only the minimum content required for the current answer may be sent:

- normalized, scope-checked user question;
- no more than 5 chunks returned by the current authorized retrieval request;
- chunk text/excerpt needed to answer the question;
- each chunk's `citation_id`;
- minimal document title, section path, version label and effective date needed to preserve provenance.

Do not send `source_url` unless a later implementation review proves it is necessary. Citation resolution and source links should remain server-side.

### 3.3 Prohibited outbound data

Never send:

- full labels, full source files, database dumps, complete indexes, or unrelated chunks;
- any record outside the five-record controlled pilot;
- patient names, contact details, identifiers, medical records, case histories, or other personal/sensitive health data;
- individualized patient circumstances or patient-specific dosage/treatment requests;
- API keys, secrets, local paths, internal credentials, or unrelated project files.

Questions containing patient-specific or identifiable health information must be rejected locally before any external request. This application is for checking published drug-label evidence, not processing patient cases.

## 4. Retrieval and generation boundary

- Generation v1 consumes only the current request's authorized **keyword retrieval** results.
- Vector and Hybrid/RRF retrieval are not part of this generation authorization v1; they may be assessed separately later.
- Evidence must already have passed the existing drug, section-intent, publication/version and evidence-quality gates before it enters the generation context.
- The generator must not retrieve additional sources, use tools, browse the web, or rely on model knowledge outside the supplied evidence.
- Evidence from different drug records or document versions must not be mixed unless the request and an explicit future policy allow it. For v1, do not mix versions.

## 5. Resource and budget limits

The following are the initial application-level limits approved for implementation. They are not a guarantee of provider-side billing behavior until verified against an actual response's usage fields.

| Limit | Initial value |
|---|---:|
| Maximum chunks per request | 5 |
| Maximum total model input tokens | 8,000 |
| Maximum generated output tokens | 1,000 |
| Maximum concurrent generation requests | 1 |
| HTTP timeout | 60 seconds |
| Automatic retries | 0 |
| Monthly application budget | USD 5.00 |
| Per-request budget reservation / guard | USD 0.005 |
| Stream | disabled |
| `n` | 1 |

At the currently listed standard prices, 8,000 input tokens plus 1,000 output tokens has a simple estimate of:

`8,000 × 0.24 / 1,000,000 + 1,000 × 1.80 / 1,000,000 = USD 0.00372`.

This estimate assumes no additional billable reasoning tokens, no price change and no other charge. The USD 0.005 per-request guard includes a margin but is not yet proven to cap provider billing.

Budget-control requirements:

1. Count the complete request context, including system prompt, question, evidence metadata and evidence text, against the 8,000-token input cap.
2. Reserve USD 0.005 before dispatch. Do not dispatch if the reservation would exceed the USD 5.00 monthly application budget.
3. Track provider-reported prompt/completion/total usage and calculate actual cost using the price snapshot recorded for that request.
4. Do not release a reservation for a timed-out or disconnected request until its billing/usage status is reconciled; the provider may have processed it.
5. No automatic retries. A manual retry is a new billable request and must pass the budget gate again.
6. The monthly application budget resets at 00:00 on the first day of each calendar month in `Asia/Singapore`.
7. The application-level gate stops subsequent requests; it is not a provider-side account spending cap. Before live use, check whether the provider account offers a separate balance or spend control and use it as an additional safeguard if available.

## 6. Thinking-mode and token-accounting condition

The model page says this model defaults to thinking mode. SiliconFlow's Chat Completions documentation says `max_tokens` excludes chain-of-thought tokens, while `enable_thinking` is documented as applying to most reasoning models. The model directory does not establish that this specific model will honor `enable_thinking=false` in the same way.

Therefore:

- The intended v1 request sets `enable_thinking=false`.
- This behavior must be verified for this exact model before any real external request.
- The verification must establish that thinking is actually disabled and that provider-reported usage is consistent with the approved token/cost controls.
- If the flag is rejected, ignored, or cannot be verified, **do not make a real request**. Keep generation disabled and revise the budget/implementation design for explicit reasoning-token accounting.

## 7. Output contract and safety requirements

The model must return JSON only. The application must parse it with a strict Pydantic schema. JSON Mode guarantees neither factual accuracy nor evidence support.

Each factual claim must:

- be written in Chinese;
- be supported only by the evidence supplied in the current request;
- contain one or more `citation_id` values from the exact current-request allowlist;
- preserve medicine names and avoid changing the source's meaning;
- retain applicable document version and section provenance in the surrounding response.

The validator must reject the entire generated answer when:

- JSON parsing or schema validation fails;
- a citation is absent, malformed, or not in the current-request allowlist;
- a factual claim has no citation;
- the requested section and cited evidence section do not match the permitted intent;
- evidence is insufficient or the answer adds unsupported medical facts;
- the output contains diagnosis, prescribing, individualized dosage, treatment decisions, or patient-specific medical advice;
- a section boundary is violated (for example, a boxed warning is used as if it were dosage-and-administration evidence).

A valid citation ID only proves citation membership, not semantic entailment. Citation membership must be checked deterministically. Claim-to-evidence support requires a separate conservative evaluation process, including regression cases and human review. Do not describe a simple citation-ID check as proof of medical correctness.

On validation failure, return a fixed safe message and do not expose the unvalidated model text:

`已检索到相关资料，但生成结果未通过引用或安全校验，暂不生成核对结论。`

On provider timeout/unavailability, return a service-unavailable state. Do not silently fall back to a different model or a fabricated rule-based answer.

## 8. Logging, audit and persistence

Permitted local audit metadata:

- request ID;
- provider and exact model ID;
- prompt/template version;
- approved pilot record identifier;
- input citation IDs and document/version identifiers;
- provider request/trace ID, if returned;
- provider-reported input/output/total token usage;
- price snapshot and calculated cost;
- latency, completion status and structured failure reason;
- output hash and claim-to-citation mapping.

Not permitted for routine generation audit storage:

- full prompt containing the source text;
- full evidence chunk text copied into a generation log;
- full raw model completion;
- API key or authorization headers;
- patient-specific information.

The current QueryAudit model may be reused only after implementation review confirms that its existing fields and JSONB metadata can store the approved metadata safely. Do not add a database migration or save model output to the database without a separate implementation decision. The retention period for audit metadata must be explicitly set before production exposure; until then, keep the endpoint internal and do not add indefinite retention of raw data.

## 9. Runtime and release controls

- `GENERATION_ENABLED=false` by default in every environment.
- Use a dedicated `GENERATION_API_KEY`; do not place the real key in source control, prompts, test fixtures or logs.
- The generation endpoint is internal-only and protected by an access-control mechanism before any live call.
- Ordinary frontend users cannot enable generation via a query parameter or request field.
- No real API call is allowed from unit tests; use a fake/mock provider.
- No automatic progression to Vector/Hybrid/RRF or frontend rollout.
- Any expansion of records, providers, models, data categories, token limits, monthly budget, persistence, or release scope requires a new explicit authorization revision.

## 10. Mandatory pre-call checks

All items below must pass before setting `GENERATION_ENABLED=true` or sending any real OpenFDA chunk to SiliconFlow:

- [ ] Recheck the live model ID, availability, price and JSON Mode capability on the provider's official model page.
- [ ] Re-read the current SiliconFlow API terms/privacy policy and confirm the intended API product is covered. The current privacy policy describes transient processing of API input/output for inference, no long-term storage or model training, and automated prompt/output security review; it also describes collection of operational metadata such as IP, model, token usage, request time and status. Personal information storage terms must be considered separately.
- [ ] Confirm account ownership/real-name requirements and account region/terms relevant to the operator.
- [ ] Verify `enable_thinking=false` for this exact model, or redesign token/cost controls before live use.
- [ ] Verify provider usage fields and reconcile the price calculation with a controlled, explicitly approved first test request.
- [ ] Confirm the application's USD 5.00 monthly budget gate and USD 0.005 reservation behavior with mock tests; verify any provider-side spend controls separately.
- [ ] Confirm that the outbound payload contains only an allowlisted question and at most five chunks from the exact authorized pilot manifest; no patient data or unrelated source text.
- [ ] Confirm that the internal endpoint is access-controlled and disabled by default.
- [ ] Confirm audit logging excludes full prompt, evidence text, raw completion and secrets.
- [ ] Confirm failure behavior, citation allowlist checks, section boundaries and safety refusal tests.
- [ ] Obtain explicit owner approval for the first real API test after the above checks pass.

Until every item passes, runtime state remains `DISABLED_PENDING_PRECALL_CHECKS`.

## 11. Revocation and change control

The project owner may revoke this authorization at any time. Revocation requires setting `GENERATION_ENABLED=false`, preventing new external requests, and rotating/revoking the dedicated API key if necessary.

A provider/model change, new OpenFDA record, additional data category, wider outbound payload, higher token limit, higher budget, new persistence behavior, ordinary frontend release, or switch to Vector/Hybrid retrieval requires a new authorization revision.

## 12. Official references reviewed on 2026-12-01

- SiliconFlow model page: https://www.siliconflow.com/models/qwen3-5-35b-a3b
- SiliconFlow Chat Completions API: https://docs.siliconflow.cn/docs/api/chat-completions-post
- SiliconFlow Privacy Policy (updated 2026-07-30): https://docs.siliconflow.cn/docs/legals/privacy-policy

This file records the project owner's implementation authorization. It is not legal advice and does not replace the operator's responsibility to comply with applicable laws, provider terms, and the rights attached to source data.
