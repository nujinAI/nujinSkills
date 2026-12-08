# Market Profiling & The Scientific Law of Edge

NujinSkills measures empirical market behavior strictly on the **66.7% In-Sample** slice before touching Blind Out-of-Sample data.

---

## 1. The Core Scientific Law of Edge

An edge exists if and only if a causal, stationary mechanism has a **non-random, sub-era invariant predictive relationship** with future barrier outcomes that **comfortably exceeds transaction friction**:

$$\text{Net Edge} = |\mathbb{E}[R_{t+h} \mid S_t]| - \text{Roundtrip Friction} > 0$$

---

## 2. In-Sample Microstructure Profiling

Before committing to any thesis, profile the target market strictly In-Sample:

```bash
python tools/validate_hypothesis.py --profile --symbol <TICKER> --tf <TIMEFRAME> --days 60
```

This reveals in one compact pass (with Blind OOS locked):
- **Volatility & Friction Feasibility:** `ATR14`, `ATR%`, roundtrip friction as % of `1x ATR`, and minimum stop distance required to clear the 10% friction floor.
- **Return Dynamics:** Lag-1 autocorrelation, 5-bar variance ratio, 20-bar path efficiency, and range volatility clustering (informing whether continuation/breakout, mean-reversion, or mixed-regime approaches fit best).
- **Regime Mix & Diurnal Profile:** In-Sample Bull/Bear/Ranging split and peak vs. quiet UTC hours.

---

## 3. Validating Hypotheses In-Sample (`tools/validate_hypothesis.py`)

For any strategy (price action, classic indicators, orderflow, or custom math), verify it strictly In-Sample before touching Blind OOS:

```bash
python tools/validate_hypothesis.py --strategy <StrategyName>.py --days 60
```

This proves **Zero Lookahead (prefix-invariance)**, **5-Slice Sub-Era Invariance**, **Permutation $p$-value**, **Actual Structural Friction Floor**, and **Diagnostic Telemetry** (regime split, MAE-MFE / winner giveback, and 1–2 bar stop-out rate).
