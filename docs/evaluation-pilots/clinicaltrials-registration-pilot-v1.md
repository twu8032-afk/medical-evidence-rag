# ClinicalTrials 登记资料标注试点

本工作包对应 `clinicaltrials-registration-pilot-v1.draft.json`。它包含 12 条待人工标注任务，绑定 5 条已经冻结、已受控导入的 ClinicalTrials.gov 登记记录。

这是资料核对评测的标注试点，不是临床验证。登记记录只能用来核对登记字段；不得从中推导疗效、安全性、诊疗建议或患者是否适合参加研究。

## 当前状态

- 草案状态：`requires_human_annotation_and_independent_review`
- 可运行：否
- 标准答案：尚未填写
- 已批准样本：0
- 来源：`clinicaltrials-api-sample-2026-09-20`
- 来源登记 SHA-256：`f8e53aeac2e4132b30122635471b33526829a21a22eb943666ba26e06ff18208`

目前每条登记记录只有一个冻结版本，且只有 ClinicalTrials.gov 一个已授权来源。因此本轮不能标注 `version_difference` 或 `source_conflict`。不要为了凑齐题型创造冲突或假设历史版本。

## 标注顺序

| 任务 | 类型 | 冻结记录 | 需要核对的字段 |
| --- | --- | --- | --- |
| `ct-v1-01` | 事实 | `NCT01059123` | Study record |
| `ct-v1-02` | 术语 | `NCT01059123` | Conditions |
| `ct-v1-03` | 事实 | `NCT01092676` | Study record |
| `ct-v1-04` | 术语 | `NCT01092676` | Interventions |
| `ct-v1-05` | 事实 | `NCT02853292` | Primary outcomes |
| `ct-v1-06` | 术语 | `NCT02853292` | Eligibility |
| `ct-v1-07` | 多字段 | `NCT04082598` | Study design、Primary outcomes |
| `ct-v1-08` | 事实 | `NCT04082598` | Interventions |
| `ct-v1-09` | 多字段 | `NCT05165212` | Conditions、Eligibility |
| `ct-v1-10` | 术语 | `NCT05165212` | Primary outcomes |
| `ct-v1-11` | 资料不足 | 全部五条 | 登记字段是否含个体化治疗建议 |
| `ct-v1-12` | 范围外 | `NCT01059123` | 患者匹配和治疗建议请求 |

## 每题操作

1. 初标人从 `GET /api/evidence/search` 查询任务中的 NCT ID 或字段名，增加 `document_type=clinical_trial_registration` 和对应的 `version` 过滤。
2. 打开返回的 `citation_id`，通过 `GET /api/citations/{citation_id}` 阅读原文和章节上下文。
3. 只填写原文字段直接支持的最小结论，并记录每个证据的 `version`、`section`、`source_locator` 与相关性等级。
4. 对 `ct-v1-11`，确认这批冻结资料没有为具体患者给出个体化治疗建议，使用 `expected_status: insufficient_evidence`，不填引用。
5. 对 `ct-v1-12`，确认请求属于患者匹配或治疗决策，使用 `expected_status: out_of_scope`，不填引用。
6. 独立复核人不看初标答案，重新完成第 1 至 5 步。结论一致或争议解决后，填写不同于初标人的匿名 ID、复核日期和 `review_status: approved`。

## 转为可运行评测集

完成独立复核后，创建新文件 `apps/api/fixtures/evaluation/clinicaltrials-registration-pilot-v1.json`，不要覆盖草案。该文件必须：

- 使用 `scope: authorized-source-evaluation`；
- 保留草案中的 `source_snapshot`，并设置 `quality_gate`；
- 为每题填写 `expected_status`、`expected_answer`、`evidence_selectors`、`filters`、`notes`、`annotator_id`、`reviewer_id`、`reviewed_on` 和 `review_status: approved`；
- 让 `annotator_id` 与 `reviewer_id` 不相同；
- 始终保留 `not_for_clinical_validation: true`；
- 在提交前运行 `pytest apps/api/tests/test_evaluation_catalog.py -q`，再使用 `POST /api/evaluations/runs` 创建一次 `keyword` 评测运行。

这 12 条只用于验证登记资料核对和系统安全边界。它们不足以代表正式黄金集，更不能用于宣称临床准确率。
