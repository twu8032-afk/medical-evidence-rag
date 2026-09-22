# OpenFDA 单文件清洗

此命令用于为药品资料核对 MVP 准备一个 OpenFDA Drug Label 文件。它只处理你明确传入的一个 `.json` 文件或一个仅包含单个 JSON 成员的 `.zip` 文件；不会扫描目录、批量处理 14 个压缩包、写入数据库、调用 Embedding API，或改写 `source/_registry/` 内的原始快照。

清洗产物是 NDJSON，每行对应一个原始标签记录。它适合成为下一阶段“受控抽样、解析和索引”的输入，而不是直接替代原始资料。

## 清洗规则

- 删除 `null`、空数组、空对象、空白字符串、只有控制字符的内容，以及包含 Unicode replacement character (`U+FFFD`) 的字符串。
- 去除 HTML 标签并保留其中的文字；合并多余空白。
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

## 下一步，不在本命令中执行

1. 从已清洗 NDJSON 中按可复现规则选择少量药品标签，而不是将全部记录送入模型。
2. 为每个选中标签记录标签 ID、`set_id`、`version`、`effective_time`、来源文件 SHA-256 和选择理由。
3. 在导入前基于 `content_sha256` 只跳过重复的检索/Embedding 输入；仍保留每个原始版本的审计记录。
4. 完成字段级解析、稳定 citation ID 和人工标注后，才进入真实药品资料黄金集评测。
