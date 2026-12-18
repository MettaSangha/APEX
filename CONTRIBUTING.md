# Contributing

APEX is a paper-trading-only quantitative research platform. Contributions
must preserve its integrity boundaries:

- **Paper-only.** No live trading, broker execution, or credential handling.
- **Fail closed.** Malformed input, missing evidence, and unevaluable
  statistics must produce explicit failure states, never silent coercion
  or misleading success.
- **Statistical honesty.** Every attempted hypothesis enters
  multiple-testing accounting; unevaluable statistics stay explicitly
  unevaluable; thresholds are not tuned against evaluation data.
- **Evidence over narrative.** Defect fixes need a reproduction, a
  regression test, and a commit message stating problem, correction,
  verification, and residual risks.

## Development

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -e '.[dev]'
python -m pytest -q   # full suite; takes roughly 15 minutes
```

Small, independently auditable commits are preferred. Do not weaken tests
to achieve a green build. Documentation claims must match implementation;
if behavior changes, update the docs in the same change.

## Reporting issues

Use GitHub issues for defects and proposals. For security issues, see
`SECURITY.md`.
