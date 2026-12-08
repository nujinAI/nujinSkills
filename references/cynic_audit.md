# Cynic Falsification Audit & Autopsy Protocol (Pillar 2)

The Cynic Audit evaluates all quantitative trading strategies against **8 Canonical Gates** implemented in `core/cynic_gates.py` and `server/cynic_gates.py` across both In-Sample (first 66.7%) and unseen Blind Out-of-Sample (final 33.3%) data.

---

## Core Standards
- **Maximum Drawdown Barrier (IS & Monte Carlo):** The 99th-percentile Monte Carlo simulated drawdown must not exceed 3.0\% (enforced by `MAX_MDD_99`).
- **Gate Matrix Verdicts:** Each gate evaluates to `PASS`, `FAIL`, or `INCONCLUSIVE`.
- **Single Source of Truth:** Gate evaluations are strictly computed by `cynic_gates.py` and rendered consistently across CLI and cockpit telemetry.

---

## 1. The 8 Canonical Gates Specification

| Gate | Name | Metric & Pass Condition | Failure Mode / Remediation |
| :--- | :--- | :--- | :--- |
| **Gate 1** | **Deflated Sharpe Ratio (DSR)** | $\text{DSR} \ge 0.95$ (penalized for trial multiplicity and non-normality) | High Sharpe achieved by lucky sequence or excessive iterations; simplify or reject overfitted candidates. |
| **Gate 2** | **Parameter Stability Surface** | No performance cliff ($> 30\%$ drop in Sharpe across neighboring $\pm 10\%$ parameter space) | Fragile parameters; use round/canonical scales and fewer degrees of freedom. |
| **Gate 3** | **Monte Carlo Stress** | $\text{MDD}_{99} \le 3.0\%$, Tail Ratio $\le 2.5$ across 1,000 reshuffled return distributions | Severe sequence risk or fat-tail losses; calibrate `risk_pct_1r`, SL/TP geometry, or `dynamic_stop_loss`. |
| **Gate 4** | **Combinatorial Purged CV (CPCV)** | Walk-Forward Out-of-Sample Sharpe retention $\ge 50\%$ | Regime overfitting; verify 5-slice Sub-Era Invariance in `validate_hypothesis.py` or apply `autopsy_strategy.py`. |
| **Gate 5** | **Regime Survival** | Profitable or neutral across Bull, Bear, and Ranging slices | Strategy bleeds in specific market phases; add causal regime permission or directional filter. |
| **Gate 6** | **Microstructure Friction** | Survives realistic spread + commission; friction $\le 10\%$ of stop distance | Edge eaten by transaction costs; lengthen holding period or widen structural stop distance. |
| **Gate 7** | **Noise Jitter Resilience** | $\ge 80\%$ Sharpe retention under randomized price jitter / quote perturbation | Micro-price dependence; relies on sub-pip execution luck rather than structural edge. |
| **Gate 8** | **Equity Linearity** | Equity curve $R^2 \ge 0.85$, positive slope, and $K\text{-Ratio} \ge 1.5$ | Lumpy or stair-step returns dependent on rare outliers; enforce consistent trade distribution or combine orthogonal strategies. |

---

## 2. Fused Pre-Flight, Audit & Autopsy Workflow

`tools/run_backtest_audit.py` fuses Pillar 2 into one guarded command:

```bash
python tools/run_backtest_audit.py --strategy <StrategyName.py> --days 60
```

1. **Automatic In-Sample Pre-Flight:** Runs `tools/validate_hypothesis.py --strategy <StrategyName.py> --days 60` on the 66.7% In-Sample split first (verifying Zero Lookahead prefix-invariance, 5-Slice Sub-Era Invariance, Friction Floor, and diagnostics). If pre-flight fails, the audit aborts before Blind OOS is touched. *(Override only if already run: `--skip-preflight`.)*
2. **8-Gate Blind OOS Audit:** Evaluates IS + unseen Blind OOS with pessimistic intrabar SL-first simulation and writes `data/audit_report.json`.
3. **Automatic In-Sample Autopsy on `REJECTED`:** If any gate fails, `autopsy_strategy.py` automatically runs strictly on In-Sample trades (never leaking Blind OOS) to diagnose where the thesis failed and suggest structural fixes. *(Disable with `--no-autopsy`.)*

---

## 3. Strict Verdict Enforcement (Anti-Hallucination Law)

1. **Zero Cherry-Picking:** Never present a strategy as "COMPLIANT", "READY", or "DEPLOYABLE" if the Cynic Audit overall verdict is `REJECTED`, and always print the verbatim 8-gate matrix.
2. **Zero Parameter Brute-Forcing:** Never manually guess decimal changes to `sl_atr_mult`, `tp_atr_mult`, or indicator periods. Refine the structural hypothesis using `validate_hypothesis.py` and `autopsy_strategy.py`.
3. **Forbidden Escape Hatch:** Never abandon a user's objective to audit or report an unrelated pre-existing strategy.
