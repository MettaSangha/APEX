# Cost sensitivity — APEX-EP-0001

Same frozen protocol, fold grid, data, and acceptance criteria; only
`protocol.cost_model` changes per preset.  The base frozen result is
the reference (see the EP bundle); this table isolates cost assumptions.

| Preset | Status | Verdict | Best candidate | Net return | Sharpe | Failed checks | Reused |
|---|---|---|---|---|---|---|---|
| zero_cost | completed | NEGATIVE | C-001 | 1.044107 | 1.858900 | 51 | yes |
| high_cost | completed | NEGATIVE | C-006 | 0.000000 | 0.000000 | 51 | yes |

A verdict change across presets is evidence about cost sensitivity;
no preset changes the frozen hypotheses, data, or gates.
