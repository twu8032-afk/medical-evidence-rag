# OpenFDA Controlled Retrieval Step 7: RRF Single-Contributor Experiment

## Scope and authorization boundary

This is one bounded internal experiment for Step 7. Both the historical baseline and this experiment use:

- the five authorized OpenFDA records only;
- the existing published index `4abd96d2-34bf-4290-8ebf-ba6002bd49e2`;
- the same 264 indexed chunks;
- the same eight-case dataset `openfda-controlled-pilot` `v1`;
- the same `rrf_k=60`.

No source NDJSON, source registry, pilot authorization, embedding authorization, chunk, or vector index was changed. The experiment sent only the evaluation query texts to the already authorized embedding provider; it did not re-embed the 264 chunks, rebuild the index, ingest documents, or expand the authorized scope.

## Variable under test

Baseline:

```text
minimum_contributors = 2
```

Experiment:

```text
minimum_contributors = 1
```

The parameter is available only to the evaluation run path, is persisted in `evaluation_runs.retrieval_config`, and defaults to `2`. The ordinary evidence and answer APIs were not changed to use this value, and no frontend strategy switch was added.

## Runs

| Run | Configuration | Result |
| --- | --- | --- |
| `1f05ffcf-e62f-4af3-9c53-a2b635558e50` | RRF, `minimum_contributors=2` | Historical controlled-pilot baseline |
| `afbebd26-37c3-4950-a181-77e79bf68c5b` | RRF, `minimum_contributors=1` | Step 7 bounded experiment |

## Aggregate comparison

| Metric | Baseline (`2`) | Experiment (`1`) | Observation |
| --- | ---: | ---: | --- |
| Recall@10 | 0.167 | 1.000 | Improved on all six answered cases |
| Citation coverage | 0.167 | 1.000 | Improved on all six answered cases |
| Citation precision | 0.167 | 0.117 | Lower because the top-10 result set contains more non-expected citations |
| MRR | 0.167 | 0.742 | Improved, but not uniformly: the ARTHROTEC table case remained at rank 5 |
| nDCG@10 | 0.167 | 0.806 | Improved, with remaining rank-quality issues |
| Status accuracy | 0.375 | 1.000 | All eight expected statuses matched in the experiment |
| Refusal accuracy | 1.000 | 1.000 | No regression in refusal cases |
| P50 latency | 5,215 ms | 2,328.5 ms | Lower in this run; provider/network variance applies |
| P95 latency | 75,775.15 ms | 26,231.5 ms | Lower in this run; not a latency guarantee |
| Failure rate | 0 | 0 | No recorded evaluation failure |

## Diagnostic interpretation

The new diagnostics show the main effect clearly:

- ARTHROTEC boxed warning: Vector candidates before threshold `33`, after threshold `0`, maximum similarity about `0.699`; Keyword returned `10`.
- ARTHROTEC dosage table: before `66`, after `0`, maximum similarity about `0.680`; Keyword returned `10`.
- PACLITAXEL warning/dosage: before `65`, after `0`, maximum similarity about `0.668`; Keyword returned `10`.
- Bleomycin indications: before `33`, after `0`, maximum similarity about `0.699`; Keyword returned `10`.
- Amikacin description: before `32`, after `0`, maximum similarity about `0.709`; Keyword returned `10`.
- bupropion contraindications: before `68`, after `1`, maximum similarity about `0.779`; Vector returned the expected citation at rank `1` and Keyword returned `10`.
- The no-answer case remained a refusal: Keyword and Vector both returned `0`, and the maximum vector similarity was about `0.402`.

Therefore, this experiment supports the following limited diagnosis:

1. The `minimum_contributors=2` consensus gate was a direct cause of the historical RRF empty results when Vector returned no candidates above `0.75`.
2. The experiment does **not** prove that the `0.75` threshold is intrinsically correct or incorrect; it only shows that the current Vector scores for five evaluated questions are below it.
3. The experiment does **not** improve Vector retrieval itself. In most cases, the result set came from the Keyword branch alone.
4. The experiment trades citation precision for recall and coverage, so it is not a general quality pass.

## Decision

**Step 7 bounded experiment: completed. Production/default promotion: rejected for now.**

`minimum_contributors=1` is retained as an internal comparison configuration only. It must not become the ordinary frontend default, and it must not be described as a validated medical retrieval strategy. The retrieval quality Gate remains `FAIL / HOLD` until a separate evaluation step establishes whether the improved recall is acceptable under a larger, human-reviewed set and whether citation precision can be controlled.

The explicit internal strategy and diagnostic record are important: this behavior is not a silent Vector-to-Keyword fallback. Nevertheless, because most experiment results came from Keyword alone, the result must be labeled as single-contributor RRF and not as successful hybrid/vector retrieval.

## Step 7 checklist

- [x] One variable changed: RRF `minimum_contributors` from `2` to `1`.
- [x] Baseline and experiment used the same five records, 264 chunks, fixed index, and eight cases.
- [x] Diagnostic data was persisted per case.
- [x] Provenance and citation IDs remained available.
- [x] No source data, authorization, index, or frontend default changed.
- [x] The quality Gate remains `FAIL / HOLD`.
- [x] Step 8: re-run the Retrieval Quality Gate. See `openfda-controlled-retrieval-quality-gate-v2.md`.
