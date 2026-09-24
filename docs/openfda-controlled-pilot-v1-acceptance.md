# OpenFDA Controlled Pilot v1 Acceptance Report

## Scope

- Snapshot date: `2026-09-24`
- Manifest: `docs/source-pilots/openfda-controlled-pilot-v1.json`
- Authorization: `authorized_for_controlled_pilot`
- Authorized by: `SanMuLi`
- Scope: five frozen OpenFDA drug-label records for local, non-clinical evidence review
- This report is not clinical validation and must not be used for diagnosis, treatment, prescribing, or dose adjustment.

The five records had already completed the controlled single-record ingestion before this acceptance check. The CLI was not run a second time: the ingestion service rejects the same immutable source file with `duplicate_file`, and a duplicate attempt would add a failed job without adding evidence. This check therefore verifies the existing successful ingestion results and their retrieval/citation behavior.

## Ingestion acceptance

All five manifest records matched a published `DocumentVersion`, a successful `IngestionJob`, the frozen source path, and the frozen source checksum. The database snapshot contains 5 published OpenFDA document versions and 264 chunks.

| Record | Manifest source record | Published version | Document version ID | Ingestion job ID | Chunks | Status |
| --- | ---: | --- | --- | --- | ---: | --- |
| ARTHROTEC | `drug-label-0001-of-0014.ndjson#1` | `38-20250814` | `7d779e73-e39f-4240-8cfb-8aee523d52c1` | `9c593bab-37ba-4c9a-9cda-f2118d7b7974` | 66 | `published` |
| bupropion | `drug-label-0003-of-0014.ndjson#105` | `4-20220113` | `42bb5f36-15c4-4b50-844b-c587a4c5fddd` | `291c3040-8543-4a47-9052-b5ea7288bf63` | 68 | `published` |
| PACLITAXEL PROTEIN BOUND PARTICLES ALBUMIN BOUND | `drug-label-0006-of-0014.ndjson#8` | `9-20230501` | `907dd293-706e-459b-84da-9cfe267eab14` | `7e052b9b-222e-48db-8202-627697eebe18` | 65 | `published` |
| Bleomycin | `drug-label-0009-of-0014.ndjson#41` | `7-20241010` | `53935954-7528-4946-86da-f4790a657956` | `cd98be6d-aa55-484e-b8cc-7f3d6f0c5802` | 33 | `published` |
| Amikacin Sulfate | `drug-label-0012-of-0014.ndjson#16` | `4-20180129` | `0485c1a9-5376-4f73-9476-b7f5a9d25199` | `99283251-e8ae-43fa-b32b-f140074d4005` | 32 | `published` |

## Keyword and citation acceptance

Each record was queried through the local keyword search API. The returned citation was then fetched through the published citation endpoint and checked for the expected title, version, and section.

| Record | Query | Citation | Section | Result |
| --- | --- | --- | --- | --- |
| ARTHROTEC | `ARTHROTEC boxed warning` | `CIT-a795ab12867a-38-20250814-20250814-F-C003` | `Boxed warning` | `PASS` |
| bupropion | `bupropion contraindications` | `CIT-992ad362ae4d-4-20220113-20220113-F-C007` | `Contraindications` | `PASS` |
| PACLITAXEL PROTEIN BOUND PARTICLES ALBUMIN BOUND | `PACLITAXEL dosage and administration` | `CIT-ab3d308a61e4-9-20230501-20230501-F-C004` | `Dosage and administration` | `PASS` |
| Bleomycin | `Bleomycin warnings and precautions` | `CIT-f687cae14ec8-7-20241010-20241010-F-C013` | `Warnings and precautions` | `PASS` |
| Amikacin Sulfate | `amikacin toxicity` | `CIT-c994f632aa19-4-20180129-20180129-F-C023` | `Adverse reactions` | `PASS` |

The query must identify the drug when several published labels contain the same section terms. A generic `adverse reactions` query is not a sufficient single-record acceptance query because keyword retrieval can rank another drug's matching section first. This is a retrieval-ranking limitation, not an ingestion or citation provenance failure.

## Authorization and safety boundary

Currently allowed by the frozen pilot manifest:

- local single-record `ingest`
- keyword `index`
- `display_excerpt`
- internal, non-clinical evidence review

Separately authorized by the Embedding Authorization Gate but not executed in this report:

- embedding for the five frozen records only
- external model transmission for the 264 chunks only
- local vector index creation for this pilot only

Still prohibited:

- full-snapshot embedding
- embedding unlisted records
- vector index creation outside this pilot
- redistribution
- clinical validation
- direct bulk ingestion
- expanding beyond these five manifest records

The OpenFDA-specific database snapshot confirms:

- published OpenFDA document versions: `5`
- OpenFDA chunks: `264`
- OpenFDA chunk embeddings: `0`
- OpenFDA vector indexes: `0`
- Embedding provider: `siliconflow / Qwen/Qwen3-Embedding-8B`
- Embedding dimensions: `4096`
- Embedding hard budget: `USD 2`

The repository may contain vector-related records for other previously completed project stages. The zero counts above are scoped to OpenFDA records and do not claim that the entire database is empty of vector data.

## Conclusion

The OpenFDA controlled pilot has passed the local keyword-retrieval and citation-traceability acceptance gate for all five frozen records: `5/5`. The Embedding Authorization Gate is now approved for the bounded five-record/264-chunk scope described in the manifest. This report records authorization only; it does not run embedding, external model calls, vector indexing, or bulk ingestion. The zero counts above confirm that no embedding execution has occurred yet.
