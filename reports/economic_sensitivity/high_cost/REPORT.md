# Economic proof decision — APEX-EP-0001-cost-high_cost

**Verdict:** NEGATIVE  
**Manifest status:** COMPLETED  
**Admissible candidates:** none

## Study checks

- **PASS** `manifest_status` — status='COMPLETED'
- **PASS** `data_audit` — passed=True, fingerprint='sha256:2f184a5d3df77e082bc94dad2cf74a70e93ecb3228c02f0355adfd1bc6266aea'
- **PASS** `data_fingerprint` — fingerprint='sha256:2f184a5d3df77e082bc94dad2cf74a70e93ecb3228c02f0355adfd1bc6266aea'
- **PASS** `fold_bounds` — actual=[[2000, 5335], [5335, 8670], [8670, 12005], [12005, 13383]], frozen=[[2000, 5335], [5335, 8670], [8670, 12005], [12005, 13383]]
- **PASS** `research_universe` — candidates=6, coverage=0, universe={'candidate_count': 6, 'coverage_rejected_hypothesis_count': 0, 'coverage_rejection_count': 0, 'eligible_candidate_count': 0, 'hypothesis_count': 6, 'rejected_candidate_count': 6, 'validation_rejected_candidate_count': 6}, expected=6

## Candidates

- **FAIL** `C-001` — net_expectancy, confidence, dsr, pbo, multiple_testing, risk, adversarial, fold_consistency, lifecycle
- **FAIL** `C-002` — net_expectancy, confidence, dsr, pbo, multiple_testing, risk, adversarial, fold_consistency, lifecycle
- **FAIL** `C-003` — net_expectancy, confidence, dsr, multiple_testing, risk, adversarial, fold_consistency, lifecycle
- **FAIL** `C-004` — net_expectancy, confidence, dsr, multiple_testing, risk, adversarial, fold_consistency, lifecycle
- **FAIL** `C-005` — net_expectancy, confidence, dsr, multiple_testing, risk, adversarial, fold_consistency, lifecycle
- **FAIL** `C-006` — net_expectancy, confidence, dsr, pbo, multiple_testing, risk, adversarial, fold_consistency, lifecycle

## Counts

```json
{
  "candidate_checks": 60,
  "failed": 51,
  "not_evaluable": 0,
  "passed": 14,
  "study_checks": 5
}
```
