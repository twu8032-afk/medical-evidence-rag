# OpenFDA 单文件清洗

此命令用于为药品资料核对 MVP 准备一个 OpenFDA Drug Label 文件。它只处理你明确传入的一个 `.json` 文件或一个仅包含单个 JSON 成员的 `.zip` 文件；不会扫描目录、批量处理 14 个压缩包、写入数据库、调用 Embedding API，或改写 `source/_registry/` 内的原始快照。

清洗产物是 NDJSON，每行对应一个原始标签记录。它适合成为下一阶段“受控抽样、解析和索引”的输入，而不是直接替代原始资料。

## 清洗规则

- 删除 `null`、空数组、空对象、空白字符串、只有控制字符的内容，以及包含 Unicode replacement character (`U+FFFD`) 的字符串。
- 去除 HTML 标签并保留其中的文字；合并多余空白。对于含 HTML 的检索字段，额外在 `html_source_fields` 留存原始 HTML 片段，供后续表格结构解析；它不是默认检索文本。
- 保留所有非空、可解析的药品语义字段，包括表格字段、`boxed_warning`、`warnings`、`contraindications`、不良反应、相互作用、特殊人群、剂量、临床药理、临床研究、`spl_unclassified_section` 等。
- 保留 `openfda`、`id`、`set_id`、`version`、`effective_time`、SPL 数据字段和主展示面板，但将它们放入 `metadata`，不放入默认 `retrieval_fields`。
- 每条记录会生成 `content_sha256`。相同哈希表示相同的可检索文本，供后续 RAG/Embedding 去重使用；清洗器不会物理删除任何重复原始记录。
- 同时生成 JSON 报告，记录输入 SHA-256、输出数量、去除数量和清洗器版本。

## 执行一个文件

从项目根目录执行。以下示例使用第一个 OpenFDA 压缩包，输出到一个不受 Git 跟踪的工作目录：

```powershell
New-Item -ItemType Directory -Force data\openfda-cleaned, data\openfda-reports | Out-Null

uv run --project apps/api python -m app.ingestion.openfda_clean_cli `
  --input "source\_registry\OpenFDA\drug-label-0001-of-0014.json.zip" `
  --output "data\openfda-cleaned\drug-label-0001-of-0014.ndjson" `
  --report "data\openfda-reports\drug-label-0001-of-0014.json"
```

一次只替换 `--input`、`--output` 和 `--report` 的文件名，处理下一份快照。清洗成功后，终端会打印输入和输出记录数；再检查报告中的 `source_sha256`、`output_records`、`removed_empty_values` 和 `removed_invalid_strings`。

清洗失败时不会覆盖已经存在的输出文件。请修复输入路径或 JSON/ZIP 问题后重试。原始文件始终保持不变。

## 全量重建 14 个清洗产物

如果尚未将旧版 NDJSON 导入数据库，且确认需要保留 HTML 表格结构，则可以用 `scripts/rebuild_openfda_cleaned.ps1` 重新生成全部 14 个 OpenFDA 清洗产物。它不会修改原始 ZIP，也不会写数据库、调用 Embedding API 或导入资料。

此操作会删除并重建**仅限**以下两个派生目录：

- `data/openfda-cleaned/`
- `data/openfda-reports/`

脚本会先确认 `source/_registry/OpenFDA/` 中的 14 个固定 ZIP 均存在；只要有一个缺失，就会在删除任何输出前退出。为防止误操作，它要求显式传入 `-ForceRebuild`：

```powershell
pwsh -File scripts\rebuild_openfda_cleaned.ps1 -ForceRebuild
```

每份 ZIP 会独立调用已有的 `openfda_clean_cli`，并输出 `1/14` 至 `14/14` 的进度。某一份失败时脚本会立即停止；已完成文件会留在新目录中，失败文件及后续文件不会生成。重新开始全量重建时，脚本会再次删除这两个派生目录并从第 1 份开始。

## 阅读单条 NDJSON

清洗产物必须维持 NDJSON 单行格式，不能为了阅读改写生成端。用独立的只读阅读器按精确 `source_record_number` 查阅一条记录：

```powershell
uv run --project apps/api python scripts\preview_ndjson.py `
  --input "data\openfda-cleaned\drug-label-0001-of-0014.ndjson" `
  --record-number 42
```

工具会先打印完整的缩进 JSON，再单独打印 `html_source_fields`。若其中存在 `<table>`、`<tr>`、`<th>` 或 `<td>`，会在第二部分原样显示，便于确认 HTML 表格源是否保留。旧版 NDJSON 没有 `html_source_fields` 时，它会明确提示而不会改写文件。

在 Windows 终端中，阅读器会主动使用 UTF-8 输出，避免药品名称中的注册商标或其他非 ASCII 字符导致预览中断。

## 发现试点候选标签

在导入前，先用只读候选发现工具按行扫描清洗产物。它不会读取整份 NDJSON 到内存、不会显示完整标签正文、不会调用数据库或 API，也不会修改输入文件。每个候选只输出选型需要的 `source_record_number`、药品名称、`id`、`set_id`、版本、生效日期、关键临床字段、保留 HTML 数量及是否存在 HTML 表格。

例如，先从第一份清洗产物中寻找同时含黑框警告、用法用量、禁忌症和 HTML 表格的标签：

```powershell
uv run --project apps/api python scripts\find_openfda_candidates.py `
  --input "data\openfda-cleaned\drug-label-0001-of-0014.ndjson" `
  --require-field boxed_warning `
  --require-field dosage_and_administration `
  --require-field contraindications `
  --require-html-table `
  --limit 5
```

可用的 `--require-field` 值为：`boxed_warning`、`dosage_and_administration`、`contraindications`、`adverse_reactions`、`adverse_reactions_table`、`drug_interactions`、`pregnancy`、`nursing`、`pediatric_use`、`geriatric_use`。重复传入该参数表示候选必须同时拥有全部字段。找不到结果时，可先移除 `--require-html-table` 或减少字段限制；这不会表示数据丢失，只说明这些条件没有同时出现在该单个输入文件中。

要一次为全部 14 份清洗产物建立可复现候选池，使用 `--input-glob` 和明确的 `--output`。工具会读取清洗器为每个 NDJSON 生成的同名报告（默认目录为 `data/openfda-reports/`），将 `source_report`、原始 ZIP 路径、`source_sha256` 和 `cleaner_version` 一并写入候选池；这使后续人工选择能回溯到具体来源快照。报告缺失或格式无效时会停止，不会生成不完整的候选池。

`--limit` 是所有输入文件共享的全局上限。为了避免候选按文件名顺序集中在第一个来源文件，推荐配合 `--per-source-limit`；`--unique-set-id` 会在全体输入中至多保留一个非空 `set_id`，避免同一标签集合的多个版本挤占短名单：

```powershell
uv run --project apps/api python scripts\find_openfda_candidates.py `
  --input-glob "data/openfda-cleaned/*.ndjson" `
  --require-field boxed_warning `
  --require-field dosage_and_administration `
  --require-field contraindications `
  --require-html-table `
  --per-source-limit 2 `
  --unique-set-id `
  --limit 28 `
  --output "data\openfda-pilot\candidates\candidate-pool.jsonl"
```

也可重复传入 `--input` 来精确指定少量文件；若报告放在其他位置，用 `--report-dir` 显式指定。候选池只是待审阅清单，不表示已经获准导入。人工审阅时仍需记录每条的选择理由；在来源授权边界确认前，不能执行试点导入。

## 人工审阅单条药品标签

`preview_ndjson.py` 仍是开发调试工具：它打印完整 JSON 和原始 HTML。`review_openfda.py` 是独立的人类审阅工具：它只读地精确读取一个 `source_record_number`，生成按临床章节组织的 Markdown，不连接数据库、不调用 API 或 Embedding，也不会更改 NDJSON。

```powershell
uv run --project apps/api python scripts\review_openfda.py `
  --input "data\openfda-cleaned\drug-label-0001-of-0014.ndjson" `
  --record-number 1 `
  --output "data\openfda-pilot\reviews\arthrotec-record-1.md"
```

不传 `--output` 时，审阅 Markdown 会输出到终端；传入时只写入该明确指定的路径。审阅文档保留源文件名、`source_record_number`、`id`、`set_id`、`version`、`effective_time` 和 `content_sha256`。它将 `paragraph`、`list`、`item`、`br`、`linkHtml` 等标记转换为可读文本，并尝试将简单、无合并单元格且表头明确的 HTML 表格渲染为 Markdown。遇到 `colspan`、`rowspan`、缺少表头或不规则列数等不能可靠保持语义的表格时，会明确提示并保留原始 HTML，而不会猜测列关系。

## 批量生成候选审阅包

对已生成的候选池，可复用同一渲染逻辑批量生成审阅 Markdown。此模式只读取候选池和相应的清洗 NDJSON；不会修改 NDJSON、访问数据库、调用 API 或调用 Embedding。输出固定到 `data/openfda-pilot/reviews/`：

```powershell
uv run --project apps/api python scripts\review_openfda.py `
  --candidate-pool "data\openfda-pilot\candidates\candidate-pool-balanced.jsonl"
```

每个审阅文件名由清洗 NDJSON 文件名与零填充 `source_record_number` 组成，例如 `drug-label-0001-of-0014-record-000001.md`，因此不同来源文件中的同一记录号也不会互相覆盖。每份 Markdown 同时保留单条记录的 `content_sha256`，以及候选池带来的 `source_sha256`、`cleaner_version` 和完整候选 `source_file`。

批处理会在写文件前检查候选池重复的 `source_file + source_record_number`、稳定文件名冲突和候选元数据与当前 NDJSON 的不一致；任一条无法定位或渲染时会报出具体候选并停止。它不会覆盖已有审阅文件。若目录中已有手工生成的同名 review，请先人工核对后移走或使用一个明确的备用 `--review-dir`，再重新执行批处理。

## 创建受控试点选择草案

完成候选审阅后，先创建“待人工选择、待许可证审查”的草案，而不是直接创建可导入的试点清单。草案冻结候选池和当前来源登记的 SHA-256，逐条核对 review 中的 provenance，并默认 `ingestion_permitted: false`、`requested_uses: []`。它不会修改 `source-registry.json`、不会改变 OpenFDA 的 `pending_license_review` 状态，也不会触发导入、索引、API 或 Embedding：

```powershell
uv run --project apps/api python scripts\create_openfda_selection_draft.py `
  --candidate-pool "data\openfda-pilot\candidates\candidate-pool-balanced.jsonl" `
  --review-dir "data\openfda-pilot\reviews" `
  --output "data\openfda-pilot\selection\openfda-controlled-pilot-v1.draft.json"
```

草案会保留全部 14 条候选，供人工从中选定 3–5 条。对每个最终选中的记录，人工必须填写 `selection_rationale`、`terms_and_use_review`、`requested_uses`、`reviewer` 和 `reviewed_on`；然后单独确认 OpenFDA 当前条款与本地 MVP 的使用边界。只有来源登记被明确更新为允许 `ingest`、`index`、`display_excerpt` 的受控试点后，才可以创建正式 manifest 并逐条执行导入。

## Controlled pilot source terms review

2026-09-23 对受控试点候选仅核对了以下官方 OpenFDA 页面：<https://open.fda.gov/terms/>、<https://open.fda.gov/license/>、<https://open.fda.gov/apis/drug/label/> 和 <https://open.fda.gov/apis/drug/label/understanding-the-api-results/>。

- Terms 和 Data Licensing 页面说明，除非另有标注，openFDA 内容、数据、文档、代码及相关材料采用 public-domain / CC0 1.0 的默认说明；Terms 同时说明，私人实体提交给 FDA 的可版权材料可能不属于该默认范围，并应在相关文档中以警告标识。
- Terms 不要求 attribution，但请求对 U.S. Food and Drug Administration / openFDA 作适当署名。License 页面也明确 CC0 不影响专利、商标、隐私、公开权或他人可能拥有的权利。
- Drug Label Overview 说明，药品生产商和分销商向 FDA 提交 Structured Product Labeling (SPL)；openFDA 返回该提交数据并为可读性重新格式化。页面明确这些内容未经 FDA 修改或验证，API 标签未必等同于当前分发产品的标签或获批标签，并提示不得依赖 openFDA 作出医疗照护决定。
- Understanding the API Results 页面要求将结果视作未验证；这与上述医疗照护免责声明一起作为资料核对场景的限制记录，而不是临床结论。

这些官方事实不构成对本项目特定动作的批准。当前 OpenFDA registry 已将冻结的五条记录标记为受控内部研究试点，`ingestion_permitted` 为 `true`；Embedding Authorization Gate 另行允许这五条记录的 264 个 chunks 进行外部 embedding 传输和本地向量索引。本次授权配置更新没有执行数据库导入、embedding 或向量索引。

在将 registry 从 pending 改为可进行试点之前，仍需单独完成并复核：所选记录的第三方例外与来源条款审查、明确的内部授权决定和允许用途、限定的记录范围与 provenance，以及经过审阅的 registry 更新。不得把上述默认权利说明推导为对任何具体导入、索引、展示或模型处理动作的已批准授权。

## 下一步，不在本命令中执行

1. 从已清洗 NDJSON 中按可复现规则选择少量药品标签，而不是将全部记录送入模型。
2. 为每个选中标签记录标签 ID、`set_id`、`version`、`effective_time`、来源文件 SHA-256 和选择理由。
3. 在导入前基于 `content_sha256` 只跳过重复的检索/Embedding 输入；仍保留每个原始版本的审计记录。
4. 完成字段级解析、稳定 citation ID 和人工标注后，才进入真实药品资料黄金集评测。

## Controlled pilot authorization harness and preflight

`openfda-controlled-pilot-v1.draft.json` 是待授权的人工作业草案，不是可执行导入清单。它保持 `ingestion_permitted: false` 时，可以运行下方只读预检，验证 3–5 条已选记录仍可按 provenance 精确定位，并报告标题来源、章节、表格块、分块数量和 canonical content hash。预检不访问数据库、不调用 embedding、不创建索引，也不修改 cleaned NDJSON 或 selection draft。

```powershell
uv run --project apps/api python scripts\preflight_openfda_pilot.py `
  --selection-draft "data\openfda-pilot\selection\openfda-controlled-pilot-v1.draft.json" `
  --output "data\openfda-pilot\preflight\openfda-controlled-pilot-v1.preflight.json"
```

预检成功不表示获得授权。正式导入入口会拒绝 pending draft，且必须同时满足：source registry 已明确批准内部研究用途；`allowed_uses` 包含 `ingest`、`index` 和 `display_excerpt`；`pilot_candidate` 为 `true`；`direct_bulk_ingestion_prohibited` 仍为 `true`；以及存在一个冻结、哈希绑定 registry/candidate pool/selection draft 的正式 authorized pilot manifest。该 manifest 只能包含 3–5 条精确定位的记录，且始终禁止用于临床验证。

2026-09-23 的人工授权已冻结在 `docs/source-pilots/openfda-controlled-pilot-v1.json`：仅含 5 条人工审阅记录，允许本地非临床证据核对中的 `ingest`、关键词 `index` 与 `display_excerpt`。2026-09-24 新增独立 Embedding Authorization Gate，仅允许这 5 条记录的 264 个 chunks 使用 `siliconflow / Qwen/Qwen3-Embedding-8B`（4096 维）并建立本地向量索引，预算上限 USD 2。全量 14 个 ZIP、未列出记录、再分发、临床验证和医疗决策支持仍然禁止；授权后仍需先运行受控 preflight 和门禁测试，才能执行实际 API 调用。

## Controlled pilot keyword evaluation baseline

5 条受控 OpenFDA 记录均已完成单条导入、发布、关键词检索和 citation 回溯。关键词基线评估集位于 `apps/api/fixtures/evaluation/openfda-controlled-pilot-v1.json`，覆盖 ARTHROTEC、bupropion、PACLITAXEL、Bleomycin 和 Amikacin Sulfate，并包含事实检索、术语检索、多证据、无答案和范围外案例。评估案例绑定记录版本、章节和 source locator，保留 registry、pilot manifest、selection draft 与 candidate pool 的哈希，且明确标记为不用于临床验证。

可以使用下方命令运行本地关键词策略评估：

```powershell
uv run --project apps/api python -m app.evaluation.cli `
  --dataset-name openfda-controlled-pilot `
  --dataset-version v1 `
  --strategy keyword `
  --limit 10
```

该评估只使用已经发布的 5 条受控记录并写入本地评估运行结果；它不会导入新资料、调用外部 API、调用 embedding 或创建向量索引。评估结果用于建立 keyword retrieval 基线，不构成临床验证或医疗建议。Embedding Authorization Gate 已通过，但本地实际执行仍必须限制为 manifest 中的 264 个 chunks，并保留 citation/provenance。

5 条记录的实际 ingestion、published、关键词检索和 citation 回溯验收结果记录在 `docs/openfda-controlled-pilot-v1-acceptance.md`。该报告确认 OpenFDA 范围内为 5 个 published document versions、264 个 chunks、0 个 chunk embeddings 和 0 个 vector indexes；它记录已批准的 embedding 范围，但不表示 embedding 已经执行。

## 单标签试点导入

清洗并不等于允许入库。当前 `docs/source-registry.json` 仅对上述冻结的 5 条 OpenFDA 记录授予受控试点许可：允许 `ingest`、`index`、`display_excerpt`，并继续明确禁止批量导入。下方命令只能用于该正式 manifest 中的一条记录，不能绕过登记门禁或扩大到其他数据。

该命令只会从一个已清洗 NDJSON 文件中按精确 `source_record_number` 读取一行，不会扫描或导入整份文件。它将 JSON/HTML 表格转换为可追溯表格块；段落和表格不会跨章节分块；超长表格按行拆分且每块重复表头。导入成功后，内容会进入现有不可变 `DocumentVersion -> Section -> Chunk -> citation_id` 链。

已使用 `openfda-label-cleaner-v1` 清洗完成的历史 NDJSON 中，JSON 形式的 `*_table` 字段仍能按表格导入，但 HTML 字符串已经转换为普通文本，不能恢复表格行列。若旧产物尚未进入数据库，可以用上方“全量重建”恢复全部 14 份输出；若已有旧产物被导入并发布，则不得删除它们，应改为生成新的清洗输出和新的 DocumentVersion。

```powershell
uv run --project apps/api python -m app.ingestion.openfda_pilot_cli `
  --input "data\openfda-cleaned\drug-label-0001-of-0014.ndjson" `
  --record-number 1 `
  --authorized-pilot-manifest "docs\source-pilots\openfda-controlled-pilot-v1.json" `
  --token-limit 700 `
  --overlap-tokens 100
```

每次仍只运行 manifest 中的一条记录；CLI 会从 manifest 获取来源路径、来源 SHA-256 和许可说明，并拒绝未列入范围或 provenance 不匹配的记录。成功后可在 `/api/evidence/search?document_type=drug_label` 复核检索结果，并打开返回的 citation 核对字段定位符。
