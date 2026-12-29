# Cost sensitivity — APEX-EP-0001

Same frozen protocol, fold grid, data, and acceptance criteria; only
`protocol.cost_model` changes per preset.  The base frozen result is
the reference (see the EP bundle); this table isolates cost assumptions.

| Preset | Status | Verdict | Best candidate | Best admissible | Net return | Sharpe | Flat candidates | Failed checks | Reused |
|---|---|---|---|---|---|---|---|---|---|
| zero_cost | completed | NEGATIVE | C-001 | none | 1.044107 | 1.858900 | C-006 | 45 |  |
| high_cost | completed | NEGATIVE | C-006 | none | 0.000000 | 0.000000 | C-006 | 48 |  |
- **high_cost**: no admissible candidate. The highest net return is C-006 (0.000000) with no measurable activity. The best active candidate is C-001 (-0.403542). A zero here is a cost floor, not evidence of robustness.

A verdict change across presets is evidence about cost sensitivity;
no preset changes the frozen hypotheses, data, or gates.
