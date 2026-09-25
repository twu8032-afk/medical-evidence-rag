# OpenFDA Controlled Retrieval Root-Cause Classification v1

## Scope and evidence boundary

This report completes the root-cause classification step for the existing OpenFDA controlled retrieval evaluation. It is intentionally bounded to:

- the five authorized OpenFDA records;
- the fixed published index `4abd96d2-34bf-4290-8ebf-ba6002bd49e2`;
- its 264 existing chunks;
- Vector run `13fbab27-99e2-4db5-a94d-285451764506`;
- RRF run `1f05ffcf-e62f-4af3-9c53-a2b635558e50`.

The classification uses the persisted results in `openfda-controlled-retrieval-diagnostic-v1.md`. The diagnostic instrumentation was added after those runs in commit `155a430`, so this step does not claim that the new per-case diagnostics were already captured for those historical runs. No new OpenFDA evaluation, embedding request, index build, database import, or source-data change was performed.

## Classification summary

| Candidate cause | Classification | Evidence and boundary |
| --- | --- | --- |
| Authorized documents missing from the index | **Ruled out for this run** | All five document versions were attached to the fixed published index, all 264 chunks had embeddings, and all seven expected citation selectors resolved to published chunks. |
| Missing expected chunks or broken citation mapping | **Ruled out for the evaluated cases** | Each expected citation resolved to a published chunk and had an embedding in the fixed index. |
| Embedding provider or request failure | **Not supported by the persisted run** | Both historical runs recorded a zero provider failure rate. This does not prove embedding quality. |
| Absolute vector threshold `0.75` | **Unconfirmed** | Historical case results do not contain candidate counts, maximum similarity, rejected scores, or expected-citation ranks. Do not lower the threshold based on the current evidence. |
| Query-to-chunk representation or section/table structure | **Unconfirmed** | The misses include warning, indication, description, and table cases, but the historical results do not contain the score/rank distribution needed to distinguish representation failure from threshold filtering. |
| RRF `minimum_contributors=2` consensus filter | **Unconfirmed as the recall root cause** | RRF did not improve the persisted metrics, but branch result lists and the candidates removed by consensus were not persisted in the historical run. The new diagnostic function can explain this in a future bounded run. |
| RRF latency overhead | **Configuration-level contributor confirmed** | RRF executes separate keyword and vector retrieval branches before fusion, and the persisted RRF run was substantially slower than Vector. The exact database/API timing split remains unmeasured. |
| Conservative empty-result behavior | **Observed behavior, not a root cause** | Most answered cases returned `insufficient_evidence` with no citations. This is safer than returning unsupported evidence, but it does not explain why the candidates were absent. |

## Root-cause decision

### Recall failure

**Status: unresolved; evidence insufficient to select one dominant root cause.**

The strongest established statement is that the failure is downstream of a complete published five-record/264-chunk snapshot and is not explained by missing expected evidence or a recorded provider failure. The available historical result shape cannot distinguish among:

1. expected chunks scoring below the absolute threshold;
2. query wording not representing the relevant chunk well;
3. structured section or table content not matching the query representation;
4. RRF candidates being removed because they appeared in only one branch.

No one of these causes is promoted to a confirmed root cause. In particular, the phrase “threshold problem” is not an authorization to change the threshold.

### Latency failure

**Status: bounded configuration contributor identified.**

RRF adds a separate keyword retrieval and vector retrieval before fusion. The persisted run shows materially higher latency than Vector, so RRF should remain an internal experiment and should not become the ordinary frontend default. This conclusion does not require changing retrieval behavior and does not establish a database-specific bottleneck.

## Quality Gate decision

**FAIL / HOLD.** The retrieval quality gate remains failed for both Vector and RRF. Keyword remains the default strategy, and ordinary frontend users must not receive a Vector/RRF strategy switch. Vector failures must not silently fall back to Keyword.

The next change may only be a separately approved, bounded experiment after the historical baseline has been re-run with the already-tested diagnostic instrumentation. That future run must remain within the same five records, 264 chunks, fixed index boundary, and authorization policy. It must persist, at minimum, vector threshold counts and scores, keyword/vector branch counts, and RRF consensus removals before any optimization variable is changed.

## Step 6 completion checklist

- [x] Fixed evidence boundary retained.
- [x] Missing documents, missing expected chunks, and recorded provider failures classified from persisted evidence.
- [x] Threshold, representation/chunking, and RRF-consensus hypotheses explicitly marked unconfirmed rather than guessed.
- [x] RRF latency contributor recorded without changing behavior.
- [x] Retrieval quality Gate remains `FAIL / HOLD`.
- [x] No threshold, ranking, fallback, authorization, source registry, embedding, or index change made.

## Next-step boundary

Step 6 ends with a non-conclusive but auditable classification. Step 7, when separately approved, is the bounded diagnostic-baseline/optimization experiment. It must not be treated as permission for a threshold change, full re-evaluation, broader ingestion, or embedding beyond the existing authorization scope.
