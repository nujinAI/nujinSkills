# Strategy Craft: Universal Trading Primitives & Causal Discipline

Simple, first-principles guide for turning market observations into testable causal strategies across any asset, timeframe, or style—without forced templates or artificial tool bans.

---

## 1. Measure the Market First (In-Sample Only)

Before choosing a thesis, measure the target market strictly on the **66.7% In-Sample slice**:
```bash
python tools/validate_hypothesis.py --profile --symbol <SYM> --tf <TF> --days <DAYS>
```
This reveals the instrument's real physics:
- **Volatility & Friction Feasibility:** `ATR%` and the minimum stop distance needed to clear the $\le 10\%$ roundtrip friction floor.
- **Return Behavior:** Does the asset persist/trend (`Lag1 AC > 0`, `VR(5) > 1`, higher `Eff20`) or snap back/mean-revert?
- **Regime Mix & Liquidity Hours:** Bull/Bear/Ranging balance and active vs. dead UTC sessions.

Let these empirical facts guide whether a trend/breakout, mean-reversion, range, or volatility thesis fits best.

---

## 2. The 4 Universal Building Blocks of Trading

Every strategy—whether pure price action, classic indicators, orderflow, or math—is built from the same basic primitives. Use only the parts your thesis actually needs:

| Primitive | Core Question | Simple Examples |
|---|---|---|
| **1. Market State (Regime)** | *What environment is the market in?* | Trending (bull/bear) vs. ranging; compressed (low vol) vs. expanding; active liquidity session vs. dead hours. |
| **2. Levels & Reference Points** | *Where does price have a meaningful reference?* | Causal swing highs/lows (`detect_swing_points(..., causal=True)`), session/range boundaries, moving averages, VWAP, Bollinger/Keltner/Donchian bands, or volume nodes. |
| **3. Behavior (The Event)** | *What is price actually doing at that state/level?* | Only two fundamental events exist: **Continuation / Breakout** (momentum carries through) or **Rejection / Reversal / Mean-Reversion** (failure and snap-back). |
| **4. Invalidation & Payoff** | *Where is the idea wrong, and how do you exit?* | Structural or volatility-scaled stop loss clearing the $\le 10\%$ friction floor, plus a logical target (fixed R, opposing level, equilibrium/mean, or trailing exit). |

Keep the thesis **parsimonious**: if a clean 2-part or 3-part rule works, do not bloat it with extra filters that starve sample size or add fragile degrees of freedom.

---

## 3. Freedom of Tools, Strictness of Causality

You are free to express these primitives using **any** causal method that fits the thesis:
- **Price & Structure:** Swing highs/lows, range breaks, candlestick expansion/rejection, session highs/lows.
- **Classic / Retail Indicators (`core/indicators.py`):** Moving averages, RSI, MACD, Bollinger Bands, ATR, ADX, Donchian, Stochastics, VWAP—classic indicators work fine when paired with a sensible regime, clean stop geometry, and positive expectancy after costs.
- **Orderflow / MTF / Cross-Asset:** Causal HTF alignment (`add_causal_mtf_features`), cross-asset RS/beta, or NujinPro orderflow suites when enabled.

**Two non-negotiable rules apply to every strategy:**
1. **100% Causal (Zero Lookahead):** Strictly backward-looking windows, shifted completed HTF bars, and causal swings. Never peek at future bars (`shift(-k)`) or full-sample statistics.
2. **Scale-Normalized & Minimal Parameters:** Prefer ATR/z-score/percentile scaling over fixed pip offsets so the logic adapts across volatility regimes, and keep tunable parameters few and round (validated empirically by Gate 1 DSR and Gate 2 $\pm 10\%$ stability).

Pillar 2 (**Blind OOS + the 8 Cynic Gates**) will ruthlessly eliminate curve-fits, fragile parameters, and cost-negative triggers—so Pillar 1 can stay simple, creative, and fast.

---

## 4. Simple Iteration Loop (Blind OOS Stays Locked Until Pre-Flight Passes)

1. **Profile (IS Only):** `python tools/validate_hypothesis.py --profile --symbol <SYM> --tf <TF> --days <DAYS>`.
2. **Code Thesis:** Author a clean vectorized strategy in `strategies/<Name>.py` (see [`strategy_interface.md`](strategy_interface.md)).
3. **In-Sample Pre-Flight:** Run `python tools/validate_hypothesis.py --strategy <Name>.py --days <DAYS>` to verify **Zero Lookahead**, **5-Slice Sub-Era Invariance**, **Friction Floor**, and diagnostic telemetry.
4. **Blind OOS Falsification:** Run `python tools/run_backtest_audit.py --strategy <Name>.py --days <DAYS>`. If any gate fails, diagnose strictly In-Sample via `tools/autopsy_strategy.py` and iterate on the underlying idea.
