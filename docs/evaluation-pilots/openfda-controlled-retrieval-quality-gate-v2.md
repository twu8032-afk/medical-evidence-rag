# OpenFDA Controlled Retrieval Quality Gate v2

## Gate scope

This report completes Step 8 for the fixed OpenFDA controlled pilot. It uses:

- dataset `openfda-controlled-pilot` `v1`;
- the same five authorized OpenFDA records;
- the published vector index `4abd96d2-34bf-4290-8ebf-ba6002bd49e2`;
- the same 264 indexed and embedded chunks;
- the frozen eight-case evaluation dataset;
- `limit=10` for both retrieval strategies.

The evaluation is an internal retrieval and technology assessment only. It is not clinical validation and must not be used for diagnosis, treatment, efficacy claims, or patient-specific medical advice.

No source NDJSON, source registry, selection draft, authorization manifest, chunk, or vector index was changed. The runs queried the existing index and sent only the evaluation query texts to the already authorized embedding provider. They did not regenerate chunk embeddings, rebuild the index, ingest documents, expand the authorized scope, or expose a strategy switch in the ordinary frontend.

## Formal Step 8 runs

| Strategy | Run ID | Index | Configuration | Status |
| --- | --- | --- | --- | --- |
| Vector | `0d6d2023-82f8-42e4-9dcb-987467d293bc` | `4abd96d2-34bf-4290-8ebf-ba6002bd49e2` | `vector-exact-cosine-v1`, limit `10` | `succeeded` |
| RRF baseline | `dbbeba80-5f5d-461c-8e95-4dd37ae491b3` | `4abd96d2-34bf-4290-8ebf-ba6002bd49e2` | `rrf-keyword-vector-v1`, `rrf_k=60`, `minimum_contributors=2`, limit `10` | `succeeded` |

The RRF run deliberately uses `minimum_contributors=2`. The Step 7 `minimum_contributors=1` run (`afbebd26-37c3-4950-a181-77e79bf68c5b`) remains a bounded comparison experiment and is not the Step 8 Gate result.

## Aggregate results

| Metric | Vector | RRF baseline | Gate interpretation |
| --- | ---: | ---: | --- |
| Recall@10 | 0.167 | 0.167 | Insufficient for promotion |
| Citation coverage | 0.167 | 0.167 | Insufficient for promotion |
| Citation precision | 0.167 | 0.167 | Low, no improvement |
| MRR | 0.167 | 0.167 | Low, no improvement |
| nDCG@10 | 0.167 | 0.167 | Low, no improvement |
| Status accuracy | 0.375 | 0.375 | Answered-case misses remain |
| Refusal accuracy | 1.000 | 1.000 | Refusal boundary held |
| Failure rate | 0.000 | 0.000 | No recorded provider/evaluation failure |
| P50 latency | 1,855.5 ms | 875 ms | Provider/network variance applies |
| P95 latency | 23,349.15 ms | 22,237.7 ms | Too variable for a user-facing promise |

Both runs completed all 8 cases. Of the 6 answerable cases, only the bupropion contraindications case returned its expected citation. The ARTHROTEC boxed-warning, PACLITAXEL multi-evidence, Bleomycin indications, Amikacin description, and ARTHROTEC dosage-table cases returned `insufficient_evidence`. The no-answer and out-of-scope cases both returned the expected refusal status with no citations.

## Diagnostic evidence and limitations

The Step 7 report already records the per-case diagnostics from the bounded RRF comparison, including vector candidate counts, maximum similarity, keyword/vector branch counts, and consensus filtering. Those diagnostics showed that the current absolute vector threshold and the two-contributor consensus behavior were important hypotheses, but did not establish that lowering a threshold or accepting a single contributor would be a generally valid quality improvement.

The newly persisted Step 8 run results contain aggregate and per-case outcomes, latency, returned citations, and failure fields. They do not contain a new `retrieval_diagnostics` object for these runs. Therefore this report does not claim new threshold, maximum-similarity, or branch-level measurements beyond the diagnostics explicitly recorded in Step 7. This is an audit limitation and a follow-up instrumentation gap, not evidence that the Gate passed.

## Gate decision

**FAIL / HOLD.** The fixed Vector and RRF configurations do not meet the retrieval quality gate. The current evidence supports retaining keyword retrieval as the ordinary default, while keeping Vector and RRF available only for internal evaluation. The ordinary frontend must not expose a Vector/RRF strategy switch, and Vector failure must not silently fall back to keyword.

The Step 7 single-contributor RRF experiment is not promoted: it improved recall and coverage in that bounded comparison by allowing keyword-only contributors, but reduced citation precision and did not prove that Vector retrieval improved. The Step 8 formal RRF baseline provides no basis for promotion.

## Remaining gates

### P0

- Keep the ordinary frontend on keyword retrieval.
- Keep the retrieval quality decision at `FAIL / HOLD`.
- Do not expand beyond the five authorized records, 264 chunks, or the fixed published index.
- Preserve explicit refusal and citation behavior; do not introduce silent Vector-to-Keyword fallback.

### P1

- Add and test persisted per-case diagnostics for formal runs: vector threshold counts, maximum similarity, returned rank, keyword/vector branch counts, and RRF consensus filtering.
- Create a larger human-reviewed retrieval evaluation set before changing thresholds or promoting a strategy.
- Compare keyword, vector, and hybrid retrieval under one frozen index with citation precision, coverage, refusal behavior, latency, and cost recorded together.

## Step 8 checklist

- [x] Fixed five-record, 264-chunk, published-index boundary retained.
- [x] Formal Vector evaluation completed: `0d6d2023-82f8-42e4-9dcb-987467d293bc`.
- [x] Formal RRF baseline evaluation completed with `minimum_contributors=2`: `dbbeba80-5f5d-461c-8e95-4dd37ae491b3`.
- [x] All 8 cases completed with no recorded evaluation failure.
- [x] Refusal accuracy remained `1.000` in both runs.
- [x] No source, authorization, ingestion, chunk, embedding, or index scope was changed.
- [x] Quality Gate decision recorded as `FAIL / HOLD`.
- [x] Keyword remains the default and Vector/RRF remain internal-only.
- [ ] New formal-run retrieval diagnostics are persisted and tested for the next diagnostic iteration.
