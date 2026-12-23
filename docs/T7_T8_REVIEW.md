# T7 / T8 independent re-review

Date: 2026-12-21. Scope: merged T7 (`b846c06`) and T8 (`ce69147`, `2663f0e`) on `main` (`HEAD 91dafb5`).

## Method

Read the merged diffs and the completion/rejection contract in `src/apex/tournament/pipeline.py`, then re-ran the T8 completion suite against the current tree and compared the reviewed behaviors with the contracts recorded in `AUDIT_FINDINGS.md` and `docs/T9_STATISTICAL_REVIEW.md`. No code changes were made by this review.

## Fact

- T8 completion is evidence-then-manifest: `candidates.json`, evidence JSONL/JSON, and `events.jsonl` are written before the evidence digest and manifest; the manifest is written after its digest and then re-verified by `manifest_completion_status`, which must be `COMPLETED`/`COMPLETED_WITH_REGISTRY_WARNING` with `evidence_intact` true or the cycle raises (`pipeline.py` 1808-1882).
- A missing/invalid registry run raises before manifest finalization, so the failure handler records `FAILED` with `failure_reason`, `completed_at`, and `failure_at` (`pipeline.py` 1835-1849, 1940-1949).
- Registry errors for eligible or coverage-rejected candidates are retained as `registry_warnings`, do not fail the cycle, and force `COMPLETED_WITH_REGISTRY_WARNING` with `registry_warning_ids` and `registry_exempt_run_ids` (`pipeline.py` 1710-1719, 1838-1861).
- T7 rejection records carry structured coverage/missing fold IDs, registry `REJECTED` runs, and are excluded from `candidates`, `ranking`, and the multiple-testing family; coverage-rejected hypotheses are excluded per the `fold_evidence_scope` note (`pipeline.py` 1479-1522, 1532-1619, 1740-1766).
- `tests/test_t8_completion.py`: 15/15 pass on the current tree (`--timeout=300`).
- `tests/test_tournament_pbo.py`: 14/14 green on the post-T9 run; no T7/T8/T9 tournament code changed after that run.

## Inference

The completion ordering and failure semantics match the intended contract: a cycle cannot claim COMPLETED without a verified manifest, and registry degradation is represented rather than silently ignored. The T7 rejection family and MT exclusion are internally consistent with the documented schema.

## Residuals / Unknowns

- No open defects found in the reviewed paths.
- The T7/T9 suite was not re-run on the final tree in this session (6.5 min wall time); it is unaffected by the later documentation/API/data-window changes. A final no-deselection full-suite run will re-confirm it.
- Registry outages produce `COMPLETED_WITH_REGISTRY_WARNING`, not failure. This is the documented owner-authorized behavior (approval gate remains the promotion control), but it means a cycle can complete while its registry record is degraded.
- A failed cycle leaves evidence written with `evidence_status: complete_unmanifested`; this is intentional for forensics and is covered by tests.

## Recommendation

Close T7 and T8 for the current scope, subject to the final full-suite confirmation. No additional code change is required for the reviewed paths.
