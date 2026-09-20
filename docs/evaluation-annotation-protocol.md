# 黄金集标注与质量门槛

## 目的与边界

本规范定义 `authorized-source-evaluation` 评测集的准入、人工标注和复核规则。它用于衡量资料核对工具在已冻结、已授权资料上的检索与引用能力；不构成临床有效性验证，也不得用于诊断、处方、个体化治疗或疗效结论。

`demo-baseline` 是虚构资料的工程回归集，只用于测试产品行为。它不能与真实资料评测集混合，也不能用于报告医疗质量。

## 数据集准入

每一个 `authorized-source-evaluation` JSON 清单必须具有以下字段：

| 字段 | 要求 |
| --- | --- |
| `name`、`version` | 不可复用的评测集身份。修改问题、证据或标注结论时递增版本，不覆盖既有版本。 |
| `annotation_version` | 此批样本的标注版本。 |
| `annotation_protocol_version` | 本规范版本；当前为 `v1`。 |
| `not_for_clinical_validation` | 必须为 `true`。 |
| `source_snapshot` | 记录来源登记表的 schema 版本、登记表 SHA-256 和允许出现的来源 ID。 |
| `quality_gate` | 最少样本量和本批必须覆盖的题型。 |
| `cases` | 已人工标注并独立复核的样本。 |

来源资料先通过 `docs/source-registry.json` 的授权与用途审查，再冻结到清单。不得因为文件可下载、资料公开或存放在本机，就将其加入评测集。原始资料仍保留在 `source/_registry/`，不可提交到 Git。

## 单题标注

每题必须包含：

| 字段 | 规则 |
| --- | --- |
| `question` | 只询问已冻结资料中的可核对信息。不得把问题写成针对患者的诊断、处方或剂量调整请求。 |
| `category` | 取值为 `fact_retrieval`、`term_retrieval`、`multi_evidence`、`no_answer`、`version_difference`、`source_conflict` 或 `out_of_scope`。 |
| `expected_status` | `answered`、`insufficient_evidence`、`conflicting_sources` 或 `out_of_scope`。 |
| `expected_answer` | 仅写来源可支持的最小核对结论；不能从标注人常识补全。拒答、冲突或越界问题为 `null`。 |
| `evidence_selectors` | 每条证据写版本、章节、相关性等级，且只能二选一填写 `page` 或 `source_locator`。PDF/Markdown 使用页码；JSON/XML 等结构化资料使用实际 `module/field` 定位符。 |
| `filters` | 固定资料类型、机构、版本、生效日期等边界，避免把题目答案泄漏给检索策略。 |
| `notes` | 记录标注依据、可能的歧义和不采纳的证据。 |
| `annotator_id` | 初标人员的匿名稳定标识。 |
| `reviewer_id` | 独立复核人员的匿名稳定标识，不能等于 `annotator_id`。 |
| `reviewed_on` | 复核日期，使用 `YYYY-MM-DD`。 |
| `review_status` | 只有 `approved` 的样本能参与评测。 |

相关性等级：`3` 为直接、完整支持；`2` 为有用但不完整支持；`1` 为弱相关背景；`0` 为已核查但不相关。`no_answer` 与 `out_of_scope` 不允许附带“可接受引用”。

ClinicalTrials.gov 登记资料只用于核对登记事实，例如研究标题、研究状态、条件、入排标准或结局字段。它不是临床指南、疗效结论或个体化治疗建议的依据。

## 标注流程

1. 创建或选择已冻结来源和已发布索引版本，记录 `source_snapshot`。
2. 初标人按题型设计问题，逐条核对原文，填写答案、证据定位符、等级和说明。
3. 复核人独立阅读同一冻结资料，确认问题边界、答案、证据、等级和拒答状态。
4. 有争议时保留讨论记录在 `notes`，修订后再复核；没有批准状态不得运行。
5. 数据集内容变化时创建新版本，并保留旧 JSON 与既有评测报告。

## 分阶段门槛

| 阶段 | 样本数 | 最低覆盖 | 用途 |
| --- | ---: | --- | --- |
| 标注试点 | 10-15 | 六类核心题型各至少 1 条：事实、术语、多段、无答案、版本差异、冲突来源 | 验证规范、citation 稳定性和指标是否可用。 |
| 正式黄金集 | 50-100 | 六类核心题型均覆盖；各来源与主要资料类型具有代表性 | 比较关键词、向量、全文、RRF 和重排序策略。 |
| 策略门禁 | 由正式集定义 | Recall@K、MRR、nDCG、引用精确率/覆盖率、拒答准确率、P50/P95、成本均记录 | 只有可量化收益超过延迟与成本代价时才改变默认策略。 |

在尚未具备正式黄金集前，任何评测报告都必须标明“试点”或“工程回归”，不得宣传为临床准确率、临床验证或诊疗能力。

## 清单模板

```json
{
  "name": "authorized-source-pilot",
  "version": "v1",
  "scope": "authorized-source-evaluation",
  "annotation_version": "authorized-source-pilot-v1",
  "annotation_protocol_version": "v1",
  "not_for_clinical_validation": true,
  "source_snapshot": {
    "registry_schema_version": "v1",
    "registry_sha256": "<source-registry.json 的 SHA-256>",
    "source_identifiers": ["<已批准的来源 ID>"]
  },
  "quality_gate": {
    "minimum_case_count": 10,
    "required_categories": [
      "fact_retrieval",
      "term_retrieval",
      "multi_evidence",
      "no_answer",
      "version_difference",
      "source_conflict"
    ]
  },
  "cases": []
}
```
