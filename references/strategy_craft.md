# Strategy Craft: Trader Profile, Market Study, Primitives & Code Contract

First-principles guide for Pillar 1: understanding the user, studying real multi-horizon market behavior, distilling repeatable systematic setup conditions + trade management, sizing risk cleanly, and coding the strategy contract.

---

## 1. Isolated User Repo & Persistent Context (`.nujin/`)

**Keep `nujinSkills` Read-Only:** Never author user strategies, broker adapters, custom indicators, or personal notes inside the installed `nujinSkills` directory—otherwise future skill updates can conflict with or overwrite user work. Instead, keep all user-owned work in the user's own repository structured as a Nujin plugin (`plugin.json`, `strategies/`, optional `brokers/` & `indicators/`, and `.nujin/`). `nujinSkills` auto-discovers it from CWD (when `plugin.json` is present), `NUJIN_PLUGIN_PATHS`, or `plugins/` symlinks (see [`plugins/README.md`](../plugins/README.md)).

Great systematic strategies are **not** produced by blindly throwing cliché indicator rules at a backtester until one turns green. Over time, Nujin builds and maintains two gitignored local memory files under `.nujin/` in the user's workspace so every research session compounds:

### 1.1 First-Run Trader Onboarding (`.nujin/trader_profile.md`)
At the start of a new user relationship (whenever `.nujin/trader_profile.md` does not exist), conduct a brief, focused interview before proposing instruments or strategies, then save the answers to `.nujin/trader_profile.md` (and update it whenever the user's goals or constraints change):

1. **Financial Goal & Horizon:** Steady cashflow/income, long-term compounding, or specific account-growth/challenge targets.
2. **Risk & Drawdown Comfort:** Target risk per trade (`risk_pct_1r`), max acceptable drawdown, and tolerance for losing streaks.
3. **Capital, Broker & Venue Reality:** Account currency, broker/exchange, fee/spread structure, leverage/margin rules, and tradable asset classes (FX, metals, indices, crypto, equities).
4. **Timeframe, Sessions & Constraints:** Preferred holding style (intraday, swing, multi-day), overnight/weekend hold rules, active timezone/sessions, and trade frequency preference.
5. **Candidate Universe:** Initial instruments and timeframes that fit the above—with explicit freedom to adapt as empirical market studies reveal cleaner opportunities.

```markdown
# Trader Profile
- **Goal & Horizon:** <e.g. steady compounding / low-DD systematic income>
- **Risk Budget:** <e.g. 0.25%–0.5% per trade, max DD <= 5%>
- **Venue & Friction:** <broker/exchange, asset classes, spread/commission notes>
- **Style & Constraints:** <intraday vs swing, overnight/weekend rules, active sessions>
- **Priority Universe:** <best-fitting symbols & timeframes; updated as research evolves>
```

### 1.2 Multi-Horizon Market Understanding & Living Journal (`.nujin/market_journal.md`)
Before authoring a strategy, study the user's candidate universe across **three horizons**—always keeping the backtest's final **33.3% Blind OOS** completely untouched when formulating testable rules:

1. **Months (Macro & Structural Regime):** Is the instrument structurally trending, mean-reverting, or trapped in dead chop? What is the dominant volatility regime?
2. **Weeks (Active Structure & Timeframe Fit):** Which instruments and timeframes currently offer the cleanest signal-to-noise and comfortably clear the $\le 10\%$ friction floor? (Profile candidates via `tools/validate_hypothesis.py --profile`.)
3. **Recent Tape → Multi-Day Repeatability (Anti-Cliché Rule):** Ask *"What concrete setup conditions are actually working in this market, and where do those exact conditions repeat across multiple days, weeks, and months?"* Distill **high-quality, observable setup conditions** grounded in real market behavior—not recycled textbook clichés (e.g., generic RSI overbought/oversold or blind MA crossovers).
4. **Compound Knowledge & Portfolio Evolution:** Record key market observations, active regimes, tested hypotheses, failure reasons (from IS autopsy), and approved strategies in `.nujin/market_journal.md`. Over time, build a **multi-strategy, multi-market portfolio** aligned with `.nujin/trader_profile.md`, shifting focus whenever another instrument or timeframe offers a superior structural fit.

---

## 2. The Scientific Law & In-Sample Profiling

An edge exists if and only if a causal mechanism has a **non-random, sub-era invariant predictive relationship** with future outcomes that comfortably exceeds transaction friction:

$$\text{Net Edge} = |\mathbb{E}[R_{t+h} \mid S_t]| - \text{Roundtrip Friction} > 0$$

Before choosing a thesis, measure the target market strictly on the **66.7% In-Sample** slice (keeping the final **33.3% Blind OOS** locked):

```bash
python tools/validate_hypothesis.py --profile --symbol <SYM> --tf <TF> --days <DAYS>
```

This reveals:
- **Volatility & Friction Feasibility:** `ATR14`, `ATR%`, roundtrip friction as `%` of `1x ATR`, and minimum stop distance required to clear the **10% friction floor**.
- **Return Physics:** Lag-1 autocorrelation, 5-bar variance ratio, and 20-bar path efficiency (showing whether continuation/breakout or mean-reversion fits best).
- **Regime Mix & Diurnal Profile:** Bull/Bear/Ranging balance and active vs. quiet UTC hours.

---

## 3. The 4 Universal Building Blocks of Trading

Every systematic strategy—price action, classic indicators, orderflow, or custom math—combines only the primitives it actually needs. **Trade management (Primitive 4) carries most of the realized expectancy**: clean invalidation, payoff asymmetry, dynamic stop ratcheting, and time/session discipline often separate a durable edge from noise far more than the entry trigger alone.

| Primitive | Core Question | Examples |
|---|---|---|
| **1. Market State (Regime)** | *What environment is the market in?* | Trending (bull/bear) vs. ranging; compressed vs. expanding volatility; active liquidity session vs. dead hours. |
| **2. Levels & Reference Points** | *Where does price have a meaningful reference?* | Causal swings (`detect_swing_points(..., causal=True)`), session/range boundaries, moving averages, VWAP, Bollinger/Keltner/Donchian bands, or volume nodes. |
| **3. Behavior (The Event)** | *What is price doing at that state/level?* | **Continuation / Breakout** (momentum carries through) or **Rejection / Reversal / Mean-Reversion** (failure and snap-back). |
| **4. Invalidation & Trade Management** | *Where is the idea wrong, and how is the trade managed to exit?* | Strategy-owned `stop_loss` (static, behind swing extremes, ATR, VWAP, Bollinger, etc.) clearing the $\le 10\%$ friction floor, plus fixed R target, opposing level, `dynamic_stop_loss = True` (breakeven/trailing), or `max_hold_bars` / `close_eod`. |

**Freedom of Tools, Strictness of Causality:** Classic/retail indicators (`core/indicators.py`), pure price structure, MTF (`add_causal_mtf_features`), and orderflow are all valid. Only two rules are non-negotiable:
1. **100% Causal (Zero Lookahead):** Strictly backward-looking windows, shifted completed HTF bars, and causal swings.
2. **Parsimonious & Scale-Normalized:** Express distances/thresholds in ATR, z-scores, or percentiles rather than fixed pips, and keep tunable parameters minimal.

---

## 4. Execution Geometry, Dynamic 1R Risk & Portfolio Diversification

- **Normalized 1R Sizing (Zero Hardcoded Capital):**
  $$\text{Dollar Risk} = \text{Balance} \times \text{risk\_pct\_1r}, \qquad \text{Units} = \frac{\text{Dollar Risk}}{|\text{Entry} - \text{Stop Loss}| \times \text{Contract Multiplier}}$$
- **Friction Floor Hurdle:** Total roundtrip friction (spread + commission + slippage) must satisfy:
  $$\text{Roundtrip Friction} \le 10\% \times |\text{Entry} - \text{Stop Loss}|$$
- **Authentic Venue Reality:** Match session hours, spreads, swaps/funding, and tick structure to the traded instrument—never substitute proxy instruments without justification.
- **Portfolio Thinking:** Instead of forcing one strategy to dominate every regime, combine 2–3 simple, orthogonal strategies (e.g. trend + mean-reversion across uncorrelated assets) and verify diversification via `tools/evaluate_portfolio.py --strategies S1.py S2.py`.

---

## 5. Strategy Code Contract & Optional Exit Mechanics

A strategy file `strategies/<Name>.py` defines a single class `<Name>` declaring `symbol` and `timeframe`, `compute_indicators(df)`, and `generate_signals(df)` returning `entry_signal` (`1`, `-1`, `0`), `stop_loss`, and `target` (`0 < SL < close < TP` for longs; `0 < TP < close < SL` for shorts).

### Optional Strategy-Owned Exit Mechanics (Class or `__init__`)
Leave unset for standard static `SL`/`TP` brackets, or declare any of:
- `dynamic_stop_loss` (`bool`, default `False`): **The strategy owns 100% of its stop-loss logic** (static, swing extreme, ATR, Bollinger, VWAP, breakeven, or anything else). When `True`, the strategy writes its desired causal `stop_loss` on every bar in `generate_signals(df)`, and both Backtest and Live identically ratchet the active stop via `ratchet_stop_loss(...)` at bar close (only tightening, never loosening).
- `max_hold_bars` (`int`): Exit at market close after `N` bars held (`TIME_STOP`).
- `close_eod` (`bool`) & `eod_close_hour_utc` (`int`, default `21`): Flatten open trades at end-of-day UTC (`EOD`).

### Canonical Skeleton

```python
import os
import sys
from typing import Any
import pandas as pd

_SKILLS_ROOT = os.environ.get("NUJINSKILLS_ROOT", os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
if _SKILLS_ROOT not in sys.path:
    sys.path.insert(0, _SKILLS_ROOT)


class NewStrategyName:
    symbol: str = "BTC/USDT"
    timeframe: str = "15m"

    # Optional causal exit mechanics (omit if not needed):
    # dynamic_stop_loss: bool = False  # Set True if strategy updates signals["stop_loss"] each bar
    # max_hold_bars: int = 24
    # close_eod: bool = False

    def __init__(self, risk_pct_1r: float = 0.0035, sl_atr_mult: float = 1.5, tp_atr_mult: float = 3.0, **kwargs: Any):
        self.risk_pct_1r = float(risk_pct_1r)
        self.sl_atr_mult = float(sl_atr_mult)
        self.tp_atr_mult = float(tp_atr_mult)

    def compute_indicators(self, df: pd.DataFrame) -> pd.DataFrame:
        data = df.copy()
        if not isinstance(data.index, pd.DatetimeIndex):
            data.index = pd.to_datetime(data.index, utc=True)
        elif data.index.tz is None:
            data.index = data.index.tz_localize("UTC")
        else:
            data.index = data.index.tz_convert("UTC")
        return data

    def generate_signals(self, df: pd.DataFrame) -> pd.DataFrame:
        data = self.compute_indicators(df)
        signals = pd.DataFrame(index=data.index)
        signals["entry_signal"] = 0
        signals["stop_loss"] = 0.0
        signals["target"] = 0.0
        return signals
```
