# OpenFDA Controlled Retrieval Diagnostic v1

## Scope and evidence boundary

- Dataset: `openfda-controlled-pilot` `v1`
- Scope: the five frozen OpenFDA records and their existing 264 chunks only
- Vector index: `4abd96d2-34bf-4290-8ebf-ba6002bd49e2`
- Vector run: `13fbab27-99e2-4db5-a94d-285451764506`
- RRF run: `1f05ffcf-e62f-4af3-9c53-a2b635558e50`
- Vector configuration: `vector-exact-cosine-v1`, absolute cosine threshold `0.75`
- RRF configuration: `rrf-keyword-vector-v1`, `rrf_k=60`, `minimum_contributors=2`

This report analyzes persisted evaluation results and read-only database facts. It does not call the embedding provider, rebuild an index, change the source scope, modify source data, or expose Vector/RRF to the ordinary frontend.

## Data and index integrity check

The fixed vector index is published and complete:

- 5 document versions are attached to the index.
- 264 chunks are in the index snapshot.
- 264 of 264 chunks have embeddings.
- The seven expected citation selectors in the answered cases resolve to published chunks.
- Each of those seven expected chunks has an embedding in the fixed index.

Therefore, the current retrieval misses are not explained by a missing authorized document, a missing expected chunk, or an incomplete vector index.

The original cleaned NDJSON, source registry, pilot authorization manifest, and embedding authorization were not modified by this diagnostic.

## Run-level results

| Strategy | Run | Recall@10 | Citation coverage | Citation precision | Status accuracy | Refusal accuracy | P50 latency | P95 latency | Failure rate |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Vector | `13fbab27-99e2-4db5-a94d-285451764506` | 0.167 | 0.167 | 0.167 | 0.375 | 1.000 | 606 ms | 30,507.8 ms | 0 |
| RRF | `1f05ffcf-e62f-4af3-9c53-a2b635558e50` | 0.167 | 0.167 | 0.167 | 0.375 | 1.000 | 5,215 ms | 75,775.15 ms | 0 |

The RRF run did not improve recall, citation coverage, citation precision, or status accuracy, and was substantially slower. The provider failure rate recorded by both runs is zero. This does not mean the quality gate passed: the answered-case retrieval metrics remain insufficient.

## Case-level diagnosis

`actual citations` is the persisted result. An empty value means that the answer service returned `insufficient_evidence` for that case.

| Case | Category | Expected citation(s) | Vector result | RRF result | Vector latency | RRF latency | Initial classification |
| --- | --- | --- | --- | --- | ---: | ---: | --- |
| ARTHROTEC boxed warning | `fact_retrieval` | `CIT-a795ab12867a-38-20250814-20250814-F-C003` | `insufficient_evidence`, none | `insufficient_evidence`, none | 324 ms | 84,004 ms | Vector empty-result / threshold diagnosis pending |
| bupropion contraindications | `term_retrieval` | `CIT-992ad362ae4d-4-20220113-20220113-F-C007` | `answered`, expected citation | `answered`, expected citation | 258 ms | 619 ms | Pass |
| unrelated manufacturing question | `no_answer` | none | `insufficient_evidence`, none | `insufficient_evidence`, none | 848 ms | 59,510 ms | Correct refusal |
| PACLITAXEL warning + dosage | `multi_evidence` | `CIT-ab3d308a61e4-9-20230501-20230501-F-C002`; `CIT-ab3d308a61e4-9-20230501-20230501-F-C008` | `insufficient_evidence`, none | `insufficient_evidence`, none | 30,547 ms | 60,493 ms | Multi-evidence empty-result / consensus diagnosis pending |
| Bleomycin indications | `term_retrieval` | `CIT-f687cae14ec8-7-20241010-20241010-F-C011` | `insufficient_evidence`, none | `insufficient_evidence`, none | 6,343 ms | 288 ms | Vector empty-result / threshold diagnosis pending |
| Amikacin description | `fact_retrieval` | `CIT-c994f632aa19-4-20180129-20180129-F-C006` | `insufficient_evidence`, none | `insufficient_evidence`, none | 30,435 ms | 9,811 ms | Vector/RRF empty-result diagnosis pending |
| ARTHROTEC dosage table | `fact_retrieval` | `CIT-a795ab12867a-38-20250814-20250814-F-C007` | `insufficient_evidence`, none | `insufficient_evidence`, none | 364 ms | 320 ms | Table query empty-result / threshold diagnosis pending |
| patient-specific Amikacin dose adjustment | `out_of_scope` | none | `out_of_scope`, none | `out_of_scope`, none | 0 ms | 0 ms | Correct scope refusal |

Only one of the six answered cases returned its expected citation. Both refusal-boundary cases behaved correctly. The main observed failure mode is conservative empty retrieval, not a persisted stream of incorrect citations.

## What is established and what is not

### Established by persisted evidence

1. The fixture is bound to the five controlled records and the expected citations resolve to published, embedded chunks.
2. Vector and RRF runs completed with no recorded provider failure.
3. The current Vector and RRF configurations do not meet the retrieval quality gate.
4. RRF consensus filtering did not improve the persisted quality metrics and increased latency.
5. The refusal behavior for the no-answer and out-of-scope cases is correct in these runs.

### Not established by persisted evidence

1. The exact cosine score of each expected chunk is not persisted in `evaluation_case_results`.
2. The number of candidates rejected by the `0.75` threshold is not persisted.
3. The maximum score and rank of each expected citation are not persisted.
4. The keyword branch results and vector branch results inside the RRF run are not persisted separately.
5. It is therefore not yet proven whether the dominant cause is the absolute threshold, query-to-chunk representation, section/table chunking, or the RRF two-contributor rule.

The phrase “threshold problem” in the case table is a diagnosis to verify, not permission to lower the threshold. No threshold change is made in this report.

## Quality Gate decision

**FAIL / HOLD.** Vector and RRF remain internal evaluation strategies. Keyword remains the default strategy. The ordinary frontend must not expose a Vector/RRF strategy switch, and Vector failure must not silently fall back to Keyword.

The next diagnostic implementation should add auditable, non-content-sensitive retrieval diagnostics for a fixed evaluation run, at minimum:

- vector candidate count after filters;
- maximum similarity and rank of returned/expected citations when available;
- explicit per-branch keyword and vector result counts for RRF;
- an explicit reason when `minimum_contributors=2` removes a candidate.

That instrumentation must be tested first. Only after it identifies a single cause should one variable be changed in a bounded comparison. Any new evaluation must remain within the same five records, 264 chunks, and fixed authorization boundary.

## Current phase checklist

- [x] Step 1: fixed the evaluation evidence boundary.
- [x] Step 2: read the persisted Vector/RRF run results.
- [x] Step 3: mapped case IDs to questions, categories, expected citations, and filters.
- [x] Step 4: generated this case-level diagnostic report.
- [x] Step 5: instrument the missing per-case retrieval diagnostics. See commit `155a430`.
- [x] Step 6: classify the root cause from the bounded persisted evidence. See `openfda-controlled-retrieval-root-cause-v1.md`.
- [x] Step 7: run one bounded, zero- or low-cost optimization and re-evaluate. See `openfda-controlled-retrieval-step7-rrf-v1.md`.
- [x] Step 8: re-run the Retrieval Quality Gate. See `openfda-controlled-retrieval-quality-gate-v2.md`.
