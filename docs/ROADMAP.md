# APEX Trading Roadmap — Ten-Year Vision and Six-Month Execution Program

**Status:** Strategic reference document (authorization AUTH-APEX-ROADMAP-001)
**Prepared:** 2026-12-18 (Haiti Standard Time, UTC-05:00)
**Repository:** `C:/Users/metta/Desktop/APEX`
**Branch:** `docs/trading-roadmap`
**Scope:** This is a trading-system development roadmap. It is not a general-purpose AGI research roadmap.

> **Strategic ambitions, not current capabilities.** The ten-year stages and six-month program describe intended direction and acceptance criteria. They do not claim that any capability already exists, that a milestone has been completed, or that delivery dates are guaranteed. Claims of completion require the acceptance criteria in this document and independent verification.

## Current implementation vs roadmap (2026-12-28)

Status aid only; it does not change the roadmap's acceptance criteria. Evidence and
scope are recorded in `governance/STATE.md` and `reports/`.

| Roadmap area | Status as of 2026-12-28 | Evidence |
|---|---|---|
| Month 1 — data, backtesting, registry, reproducibility | Implemented for public Binance.US spot bars: local SQLite store, fail-closed range reads, cost model with deferral, append-only registry, reproducible run IDs | 491 collected tests / 45 modules green; proof harness |
| Month 2 — strategy research engine | Implemented as a tournament pipeline with hypotheses/variants, coverage/rejections, and multiple-testing gates | `src/apex/tournament/`; test suite |
| Month 3 — statistical validation | Implemented: purged folds, DSR/PBO, block bootstrap, multiple testing. APEX-EP-0001 on real data is NEGATIVE (0/6 admissible), with the full bundle committed | `reports/economic_proof/REPORT.md`, commit `d2b9c02` |
| Month 4 — ML strategy intelligence | Not evidenced in this repository; no ML strategy result is claimed | — |
| Month 5 — portfolio and execution intelligence | Paper execution, order lifecycle, duplicate/rejection handling, and portfolio constraints implemented; independent risk approval workflow not built | paper/portfolio tests; governance open item A6 |
| Month 6 — autonomous research institution | Not built: no automated discovery, prioritization, retirement, or dashboard exploration | — |

Cross-cutting: live trading is absent by design (paper only); the §182 hold remains
active; no push, force-push, or history rewrite was performed in this reconciliation.

---

## 1. Mission

Integrate the APEX Ten-Year Trading Roadmap / Six-Month Compression Strategy into the GitHub repository as a durable strategic reference. The roadmap defines the strategic direction of APEX:

**Build an autonomous quantitative research and trading institution capable of discovering, testing, validating, managing, and continuously improving trading strategies under rigorous statistical, execution, and risk controls.**

## A. Mission and North Star

APEX is intended to become an autonomous quantitative research and trading institution. Its long-term capabilities should include:

- Market intelligence and asset discovery.
- Quantitative research.
- Automated hypothesis generation.
- Strategy discovery and evaluation.
- Machine-learning-driven research.
- Statistical validation.
- Portfolio construction.
- Capital allocation.
- Execution intelligence.
- Risk management.
- Continuous research and improvement.

**Guiding principle:** APEX must discover whether a genuine, exploitable trading edge exists, establish evidence for that edge, and manage it under controlled risk.

## B. Ten-Year Strategic Roadmap

These are strategic ambitions, not claims that the capabilities already exist or guaranteed delivery dates.

**Year 1 — Quantitative Research Foundation**
- Reproducible research infrastructure.
- Reliable market data.
- Backtesting and validation.
- Strategy evaluation.
- Research provenance.

**Year 2 — Strategy Discovery**
- Automated hypothesis generation.
- Strategy generation and testing.
- Feature discovery.
- Research automation.

**Year 3 — Machine Learning**
- Predictive models.
- Regime detection.
- Feature selection.
- Model evaluation and calibration.

**Year 4 — Portfolio Intelligence**
- Multi-strategy portfolios.
- Position sizing.
- Exposure management.
- Correlation-aware allocation.

**Year 5 — Autonomous Research**
- Automated experiments.
- Strategy evolution.
- Research prioritization.
- Strategy degradation detection.

**Year 6 — Multi-Market Intelligence**
- Additional asset classes and venues.
- Market-specific research.
- Execution simulation.
- Liquidity modeling.

**Year 7 — Institutional Risk Engine**
- Portfolio-level risk.
- Execution risk.
- Adaptive exposure controls.
- Independent risk oversight.

**Year 8 — Self-Improving Trading Operation**
- Continuous research.
- Automated validation.
- Strategy retirement.
- Research orchestration.

**Year 9 — Capital Allocation Institution**
- Strategy portfolio management.
- Capital allocation.
- Diversification.
- Performance attribution.

**Year 10 — Autonomous Quantitative Institution**
- Integrated research and execution.
- Portfolio management.
- Continuous validated improvement.
- Independent risk governance.

## C. Six-Month Execution Program

### Month 1 — Institutional Foundation
- Architecture and repository audit.
- Market-data infrastructure.
- Dynamic top-10 eligible asset discovery.
- Data validation and provenance.
- Feature engineering.
- Event-driven backtesting.
- Transaction costs, fees, slippage, and market-impact modeling.
- Experiment registry.
- Reproducibility.

**Acceptance:** A clean environment can reproduce a documented strategy experiment with verified data provenance and realistic trading costs.

### Month 2 — Strategy Research Engine
- Strategy templates.
- Momentum research.
- Mean-reversion research.
- Trend-following research.
- Volatility-based research.
- Cross-sectional ranking.
- Feature selection.
- Parameter search.
- Automated backtesting.
- Strategy comparison and rejection.

**Acceptance:** APEX can systematically generate, evaluate, rank, and reject strategy hypotheses.

### Month 3 — Statistical Intelligence
- Purged and nested walk-forward validation where appropriate.
- Leakage detection.
- Survivorship-bias prevention.
- Deflated Sharpe analysis.
- Multiple-testing correction.
- Trial accounting.
- Dependence-aware bootstrap.
- Regime-specific evaluation.
- Out-of-sample testing.
- Adversarial review.

**Acceptance:** APEX can distinguish promising backtests from statistically credible evidence of an edge.

### Month 4 — Machine-Learning Strategy Intelligence
- Supervised learning.
- Classification and regression.
- Feature stability.
- Regime detection.
- Ensemble experiments.
- Dynamic signal weighting.
- Model calibration.
- Drift detection.
- Out-of-sample model comparisons.

**Acceptance:** At least one approach demonstrates a defensible improvement over a simpler baseline after realistic costs and out-of-sample evaluation.

### Month 5 — Portfolio and Execution Intelligence
- Portfolio construction.
- Position sizing.
- Exposure constraints.
- Correlation management.
- Drawdown limits.
- Strategy-level risk limits.
- Paper broker integration.
- Order lifecycle management.
- Duplicate-order protection.
- Rejected-order handling.
- Execution monitoring.
- Portfolio performance reporting.

**Acceptance:** Multiple validated strategies can operate in paper trading with reliable order handling and independent risk enforcement.

### Month 6 — Autonomous Research Institution
- Automated opportunity discovery.
- Hypothesis generation.
- Experiment prioritization.
- Strategy generation and validation.
- Strategy registry.
- Portfolio allocation.
- Paper execution.
- Performance monitoring.
- Strategy degradation detection.
- Automated retirement recommendations.
- Research dashboard.
- Technical documentation.

**Acceptance:** APEX completes a reproducible end-to-end research-to-paper-trading cycle with independently verified results.

## D. Target Architecture

Document the intended architecture. Each component's responsibilities and dependencies are described below. **Do not claim that a component is implemented merely because it appears in the roadmap.**

1. **Market Intelligence** — asset discovery, market data ingestion, normalization, validation, provenance, and coverage/quality gating.
2. **Quantitative Research Engine** — strategy templates, hypothesis generation, feature engineering, parameter search, backtesting, and strategy comparison/rejection.
3. **Statistical Validation Engine** — purged/nested walk-forward validation, leakage/survivorship controls, multiple-testing correction, deflated Sharpe, bootstrap/interval estimation, regime evaluation, and out-of-sample testing.
4. **Portfolio Intelligence** — portfolio construction, position sizing, exposure constraints, correlation management, drawdown/risk limits, and performance attribution.
5. **Execution Engine** — paper broker integration, order lifecycle, duplicate/rejected-order handling, execution monitoring, and cost/impact modeling.
6. **Autonomous Research Loop** — opportunity discovery, experiment prioritization, strategy generation/validation, registry, allocation, monitoring, degradation detection, and retirement recommendations.
7. **Independent Risk and Authorization Controls** — independent risk oversight, authorization boundaries, paper-only enforcement, auditability, and governance.

Dependencies: Market Intelligence feeds the Research Engine; the Research Engine feeds the Statistical Validation Engine; validated strategies feed Portfolio Intelligence; Portfolio Intelligence and Execution Engine form the paper execution loop; the Autonomous Research Loop orchestrates the cycle; Independent Risk and Authorization Controls govern every stage. No component is claimed implemented until its acceptance criteria and independent verification are recorded.

## E. Research and Engineering Principles

1. Evidence before architecture changes.
2. Experiments before assumptions.
3. Out-of-sample performance before performance claims.
4. Reusable capabilities before isolated patches.
5. Ablations before declaring success.
6. Independent verification before integration.
7. Reproducibility before publication.
8. Risk management throughout development.
9. Failed experiments must produce useful knowledge.
10. No strategy is considered validated until its limitations are understood.

## F. Strategic Priorities

Use this priority order:

1. Reliable market data.
2. Trustworthy backtesting.
3. Statistical validation.
4. Strategy discovery.
5. Portfolio construction.
6. Paper execution.
7. Research automation.
8. Additional market expansion.

Do not prioritize complexity over verified capability.

## G. Six-Month Success Scorecard

Track:

- Data integrity.
- Research automation.
- Backtest realism.
- Statistical validation.
- Machine-learning research.
- Portfolio intelligence.
- Paper execution.
- Research autonomy.
- Reproducibility.
- Security and governance.

Every outcome must have measurable acceptance criteria.

---

# 3. Mandatory Roadmap Reference Protocol

This is a critical part of the authorization. The roadmap must become a working development reference.

After creating it:

1. Read `docs/ROADMAP.md` before beginning any substantial new APEX development task.
2. Identify the applicable strategic milestone and six-month phase.
3. Reference the relevant roadmap section in research plans, experiment specifications, development plans, and pull requests.
4. Include a roadmap alignment statement in substantial implementation reports.
5. Identify the specific acceptance criterion the work is intended to advance.
6. Distinguish completed work from partially completed work and proposed work.
7. Update roadmap progress only when supported by verifiable evidence.
8. Record blocked milestones and dependencies rather than silently skipping them.
9. If a proposed task does not advance the roadmap, explain why it is nevertheless necessary.
10. If the roadmap conflicts with current technical evidence, report the conflict and recommend a revision rather than silently changing direction.

For substantial work, use this reporting format:

**Roadmap alignment**
- Ten-year milestone:
- Six-month phase:
- Relevant roadmap section:
- Intended capability:
- Acceptance criterion:
- Evidence produced:
- Remaining gaps:

The roadmap is a strategic source of direction, not permission to bypass task-specific authorization.

---

# 4. Execution and Git Authorization

You are explicitly authorized to:

1. Inspect the repository, branches, current working tree, and existing documentation.
2. Create `docs/ROADMAP.md`.
3. Add the roadmap reference protocol.
4. Validate internal consistency and Markdown formatting.
5. Review the complete diff for accuracy and unintended modifications.
6. Run appropriate documentation checks.
7. Create a dedicated documentation branch named `docs/trading-roadmap`.
8. Commit the document on that branch.
9. Push the branch to the existing GitHub origin.
10. Open a separate pull request against `main`, if the branch and repository state permit.

Before creating the branch:
- Confirm the repository root.
- Confirm the current branch and working-tree state.
- Fetch remote references.
- Verify the correct base branch.
- Check whether the branch name already exists.
- Preserve all existing work.
- Do not overwrite or reset any existing branch.

If the dedicated branch already exists, stop and report its state instead of resetting or overwriting it.

If another documentation task is already using the same file or branch, stop and report the conflict.

---

# 5. Strict Prohibitions

This authorization does NOT permit:

- Merging any pull request.
- Closing existing pull requests.
- Deleting branches.
- Force-pushing.
- Rewriting published Git history.
- Modifying unrelated source code.
- Modifying tests or trading algorithms.
- Changing exchange configuration.
- Changing live or paper execution settings.
- Starting live trading.
- Using real capital.
- Changing credentials or secrets.
- Deploying autonomous execution.
- Running new strategy experiments.
- Changing existing experiment results.
- Claiming unverified roadmap milestones are complete.

Existing pull requests and branches are preserved; this document does not
merge, close, delete, or rewrite anything.

Preserve all existing research, security, and authorization boundaries.

---

# 6. Quality Control

Before committing:

- Verify that the document accurately describes APEX as a trading system.
- Verify that the ten-year and six-month programs are internally consistent.
- Verify that all milestones are framed as objectives rather than completed capabilities.
- Check for unsupported claims.
- Check for duplicated or contradictory roadmap sections.
- Check Markdown rendering and repository conventions.
- Verify that only the authorized documentation file is changed.
- Review the final staged diff.

If any additional files must be changed, stop and request authorization.

---

# 7. Completion Report

Return:

1. Repository root and base branch.
2. New branch name.
3. Exact file created.
4. Summary of document contents.
5. How the roadmap reference protocol works.
6. Validation results.
7. Exact files changed.
8. Commit hash.
9. Push verification.
10. Pull request URL.
11. Outstanding risks or conflicts.

---

# 8. Stop Condition

Stop after opening the pull request.

Do not merge.

Do not begin implementation of the six-month program.

The next stage will be a separate authorization to perform a read-only gap assessment against the newly committed roadmap, followed by a prioritized execution plan.

**Final instruction:** The roadmap must become an actively referenced strategic control document for APEX development. It must guide work, research priorities, and acceptance criteria continuously—not merely exist as documentation.