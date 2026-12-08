# 3-Pillar Alpha Pipeline

Universal, paradigm-agnostic pipeline: **(1) Find & Formulate Edge → (2) Stress-Test & Falsify → (3) Execute & Monitor**.

---

```
[ Pillar 1: Find & Formulate Edge (In-Sample Only: First 66.7% of Bars) ]
  -> Parse mandate & risk budget; ingest authentic data; lock final 33.3% as Blind OOS.
  -> Profile asset physics (`validate_hypothesis.py --profile`).
  -> Form the simplest causal thesis from universal trading primitives (`references/strategy_craft.md`).

[ Pillar 2: Stress-Test & Falsify ]
  -> IS Pre-Flight (`tools/validate_hypothesis.py --strategy`): Zero Lookahead, 5-Slice Sub-Era
     Invariance, Friction Floor (<= 10% of SL), and diagnostics BEFORE touching Blind OOS.
  -> Adversarial 8-Gate Cynic Audit (`tools/run_backtest_audit.py`) across IS + Blind OOS.
  -> On rejection, diagnose strictly In-Sample via `tools/autopsy_strategy.py` and refine.

[ Pillar 3: Execute & Monitor ]
  -> Hot-deploy to paper first -> promote with `NUJIN_LIVE_TRADING=1` -> monitor live telemetry.
```

---

## Pillar 1: Measure, Lock Blind OOS & Formulate Simple Causal Thesis
- **Parse Mandate & Risk Budget:** Extract user constraints (asset, horizon, drawdown, or requested style/indicators) and derive dynamic risk budgets via `core.risk.parse_prompt_to_risk(...)`.
- **Authentic Ingestion & Inviolable 2/3 vs. 1/3 Split:** Ingest authentic candles matching the traded venue (Spot/CFD, Futures, Crypto, Equities). All profiling, research, and pre-validation occur strictly inside the first **66.7% In-Sample** segment. The final **33.3% Blind OOS** stays completely untouched until Pillar 2's audit.
- **Profile Market Physics First:** Run `python tools/validate_hypothesis.py --profile --symbol <SYM> --tf <TF> --days <DAYS>` to inspect volatility (`ATR%`), friction-to-ATR feasibility, trend persistence vs. mean-reversion (`Lag1 AC`, `VR(5)`, `Eff20`), regime mix, and peak UTC hours.
- **Build the Simplest Testable Thesis:** Combine only the basic trading primitives needed—**Market State (Regime)**, **Levels & Reference Points**, **Behavior (Continuation/Breakout vs. Rejection/Reversal)**, and **Invalidation & Payoff** (see [`references/strategy_craft.md`](strategy_craft.md)). Price action, classic/retail indicators, orderflow, or custom math are all valid as long as they are **100% causal**, **minimal**, and **sized via `risk_pct_1r`**.

## Pillar 2: In-Sample Pre-Flight & 8-Gate Blind OOS Falsification
- **In-Sample Pre-Flight (`tools/validate_hypothesis.py`):**
  Run `python tools/validate_hypothesis.py --strategy <Name>.py --days <DAYS>` strictly on the 66.7% In-Sample split:
  - Must pass **Prefix-Invariance Causality** (zero lookahead).
  - Verify positive net expectancy, **5-Slice Sub-Era Invariance**, **Friction Floor** ($\le 10\%$ of SL), and diagnostic telemetry.
- **Adversarial 8-Gate Cynic Audit (`tools/run_backtest_audit.py`):**
  Run `python tools/run_backtest_audit.py --strategy <Name>.py --days <DAYS>` across In-Sample and unseen Blind OOS (see [`references/cynic_gates_protocol.md`](cynic_gates_protocol.md)).
  - **Forbidden:** Brute-force parameter decimal sweeps or recycling old strategies.
  - **Required:** Diagnose gate failures strictly In-Sample via `tools/autopsy_strategy.py`, refine the thesis or pivot asset/timeframe, re-validate In-Sample, and re-audit until all 8 gates `PASS`.

## Pillar 3: Live Execution & Ongoing Monitoring
- Deploy approved strategies to paper mode first, verify live signals, and promote to live only with `NUJIN_LIVE_TRADING=1` armed (see [`references/bot_operations.md`](bot_operations.md)).
