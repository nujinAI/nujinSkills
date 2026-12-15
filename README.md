# ⚡ nujinSkills — Universal Quantitative Trading Engine as an AI Agent Skill

[![System: NujinAI](https://img.shields.io/badge/System-NujinAI-blue.svg)](SKILL.md)
[![Pillar 1: Strategy Craft](https://img.shields.io/badge/Pillar%201-Trader%20%26%20Market%20Edge-emerald.svg)](references/strategy_craft.md)
[![Pillar 2: 8-Gate Cynic](https://img.shields.io/badge/Pillar%202-8--Gate%20Cynic%20Audit-amber.svg)](references/cynic_audit.md)
[![Pillar 3: Bot Ops](https://img.shields.io/badge/Pillar%203-Live%20Execution%20%26%20Monitor-cyan.svg)](references/bot_operations.md)
[![Chart Copilot](https://img.shields.io/badge/Visual-AI%20Chart%20Copilot-indigo.svg)](references/chart_copilot_protocol.md)
[![Telemetry API](https://img.shields.io/badge/Telemetry-JSON%20API-sky.svg)](references/telemetry_api.md)

> **Turn any AI coding agent into a systematic quant researcher that learns your trading profile, understands real multi-horizon market behavior, battle-tests every idea through 8 institutional stress gates, and executes safely—100% on CPU.**

> [!CAUTION]
> This project is in an early stage and is provided for **educational and research purposes only**. Nothing herein constitutes financial or investment advice. Participating in financial markets carries substantial risk of loss—never trade or risk more capital than you are willing to lose.

---

## 🎯 What is nujinSkills?

**nujinSkills** is an open-source, agent-agnostic **AI Quant Skill and Systematic Trading Framework**. It transforms an AI coding agent (in Antigravity, Claude Code, Cursor, Codex, or Windsurf) into a compounding quantitative research and execution partner.

> [!IMPORTANT]
> **Most traders lose money not because markets are unbeatable, but because they lack an A–Z framework for building and battle-testing real edges. `nujinSkills` solves this.**

Instead of blindly cycling through textbook indicator clichés ("try EMA cross → tweak → repeat") until a backtest looks green, `nujinSkills` is built on a clean **3-Pillar Systematic Architecture**:

1. **Pillar 1 — Understand Trader & Market, Formulate Edge (Universal & Generic):**
   - **Know the Trader First (`.nujin/trader_profile.md`):** On first run, the agent interviews you to capture your financial goals, risk/drawdown limits, capital/broker constraints, preferred sessions, and holding style—so research focuses only on instruments and timeframes that actually fit you.
   - **Understand the Market Across Horizons (`.nujin/market_journal.md`):** Studies candidate markets across **Months → Weeks → Recent Tape** (strictly on the In-Sample slice for testable rules) to find where clean structure and **repeatable multi-day setup conditions** genuinely occur—compounding market knowledge and evolving into a multi-market portfolio over time.
   - **Generic Primitives & Trade-Management Leverage:** Any causal tool is welcome (price action, classic indicators, orderflow, MTF, custom math, or plugins). Pillar 1 emphasizes **setup quality + structural trade management** (invalidation geometry, payoff skew, dynamic stop ratcheting, time/session exits, friction clearance)—because trade management carries most of the realized edge.
2. **Pillar 2 — Battle-Test & Falsify (The Institutional Crucible):**
   - Chronologically locks the final **33.3%** of data as untouched **Blind Out-of-Sample**.
   - Runs fused In-Sample pre-flight (**Zero Lookahead** prefix-invariance, **5-Slice Sub-Era Invariance**, **Friction Floor**) before touching Blind OOS, then enforces all **8 Canonical Cynic Gates** with automated In-Sample **Autopsy** on rejection.
3. **Pillar 3 — Execute & Monitor (Always-On Bot, Supervision Schedules & Safe Live Interlock):**
   - Deploys approved strategies to **paper trading first** via `tools/bot_control.py`, offers **background execution + OS reboot persistence** so the bot survives restarts, sets up **timeframe-aware AI supervision schedules/timers** (e.g., pre-session, intraday, and EOD check-ins for day trading; daily/weekly for swing), requires an explicit `NUJIN_LIVE_TRADING=1` interlock for live execution, and enforces verbatim telemetry with zero silent fallbacks.

---

## 🔄 The Universal 3-Pillar Pipeline

```
[ Pillar 1: Understand Trader & Market -> Formulate Edge (In-Sample Only: First 66.7% of Bars) ]
  0. Load `.nujin/trader_profile.md` (or interview user on first run) & read `.nujin/market_journal.md`.
  1. Select best-fitting instruments & timeframes for the user's profile; sync history (`tools/sync_market_data.py`).
  2. Study multi-horizon market behavior (Months -> Weeks -> Recent Tape) & profile physics In-Sample (`tools/validate_hypothesis.py --profile`).
  3. Distill repeatable multi-day setup conditions + structural trade management in `strategies/<Name>.py`.

[ Pillar 2: Stress-Test & Falsify (Fused IS Pre-Flight -> Blind 33.3% OOS -> Auto-Autopsy) ]
  4. Run `tools/run_backtest_audit.py --strategy <Name>.py --days <DAYS>`.
     - Auto-runs IS pre-flight first (aborts before Blind OOS if lookahead or friction fails).
     - Evaluates IS + unseen Blind OOS across all 8 Cynic Gates.
     - On `REJECTED`, auto-runs IS-only `autopsy_strategy.py` -> refine & log lessons to `.nujin/market_journal.md`.
  5. Build & verify multi-market diversification: `tools/evaluate_portfolio.py --strategies S1.py S2.py`.

[ Pillar 3: Execute & Monitor ]
  6. Register & hot-deploy to paper first -> promote with `NUJIN_LIVE_TRADING=1` -> supervise live telemetry.
```

---

## 💎 Core Principles & Invariants

1. **Isolated Plugin Architecture (Read-Only Engine):** Keep all of your strategies, custom broker integrations, indicators, and `.nujin/` memory in **your own separate repo** via the plugin interface (`plugin.json` + `strategies/` / `brokers/` / `indicators/`), auto-discovered from your working directory, `NUJIN_PLUGIN_PATHS`, or `plugins/` symlinks ([`plugins/README.md`](plugins/README.md))—so `nujinSkills` updates never overwrite or conflict with your work.
2. **Universal & Extensible Alpha:** Pillar 1 stays completely agnostic across asset classes, timeframes, and signal styles (price action, 201 TA-Lib indicators in `core.indicators`, causal swings in `core.market_structure`, 103-coordinate basis in `core.feature_factory`, or external plugins).
3. **Trade Management First:** Clean invalidation (`stop_loss`), optional bar-by-bar causal stop ratcheting (`dynamic_stop_loss = True`), time/EOD stops (`max_hold_bars`, `close_eod`), and fractional equity sizing (`risk_pct_1r`)—with zero hardcoded account balances or fixed lot sizes.
4. **Strict Causality & Blind OOS Isolation:** Research and pre-validation occur exclusively on the first **66.7%** In-Sample slice. The final **33.3%** Blind OOS remains untouched until final audit.
5. **Positive Net Expectancy ($\mathbb{E}[R] > 0$) After Realistic Friction:**
   $$\mathbb{E}[R] = (W \times R_{\text{win}}) - ((1 - W) \times 1.0) - \text{Friction} > 0, \qquad \text{Friction} \le 10\% \times |\text{Entry} - \text{Stop Loss}|$$
6. **Visual HTML Report Artifacts:** Automatically generates self-contained, institutional HTML reports for market analysis, edge research, backtest & 8-Gate audits, trade autopsies, portfolio evaluations, and live performance reviews ([`references/report_artifacts.md`](references/report_artifacts.md)).
7. **Zero Silent Fallbacks & Verbatim Audit Transparency:** Missing/degraded data fails loudly, and every audit prints the full verbatim 8-Gate Cynic matrix and overall verdict.

---

## 🛡️ The 8 Institutional Cynic Stress Gates

Before any strategy is approved for deployment, it must survive the full adversarial falsification suite ([`references/cynic_audit.md`](references/cynic_audit.md)):

| Gate | Name | Pass Condition | Institutional Purpose |
| :--- | :--- | :--- | :--- |
| **Gate 1** | **Deflated Sharpe Ratio (DSR)** | $\text{DSR} \ge 0.95$ | Penalizes Sharpe for selection bias and trial multiplicity (López de Prado). |
| **Gate 2** | **Parameter Stability Surface** | $< 30\%$ drop across $\pm 10\%$ params | Rejects overfitted "needle-in-a-haystack" parameter cliffs. |
| **Gate 3** | **Monte Carlo Stress** | $\text{MDD}_{99} \le 3.0\%$, Tail Ratio $\le 2.5$ | Falsifies sequence risk and fat-tail ruin probability across 1,000 runs. |
| **Gate 4** | **Walk-Forward CPCV** | OOS Sharpe retention $\ge 50\%$ | Prevents regime overfitting across non-contiguous market blocks. |
| **Gate 5** | **Regime Survival** | Profitable/neutral across all market phases | Tests robustness in Bull, Bear, and Ranging market slices. |
| **Gate 6** | **Microstructure Friction** | Roundtrip cost $\le 10\%$ of stop distance | Ensures the edge is not eaten alive by real-world spread and slippage. |
| **Gate 7** | **Noise Jitter Resilience** | $\ge 80\%$ Sharpe retention under price jitter | Rejects strategies dependent on micro-tick sequence luck. |
| **Gate 8** | **Equity Linearity** | Curve $R^2 \ge 0.85$, $K\text{-Ratio} \ge 1.5$ | Demands consistent, steady growth over erratic outlier spikes. |

---

## 🚀 How to Use nujinSkills

You do not need to run any scripts or memorize CLI commands yourself. The AI agent knows the entire framework through [`SKILL.md`](SKILL.md) and executes every step autonomously from A to Z.

### 1. Install the Skill (Standardized)

**Universal Agent Install (`skills.sh` — Antigravity, Claude Code, Cursor, Codex, OpenCode, Hermes):**
```bash
npx skills add nujinAI/nujinSkills
```

**OpenClaw / ClawHub:**
```bash
clawhub install nujinskills
```

> **First-Run Setup:** On your first prompt, your AI agent will automatically create `.venv` and install `requirements.txt` (or ask once for permission to run it), then run a brief onboarding interview to create your gitignored `.nujin/trader_profile.md`.

<details>
<summary>Alternative: Manual Clone (Secondary)</summary>

```bash
git clone https://github.com/nujinAI/nujinSkills.git
```
Then open the cloned folder in your AI coding environment (Antigravity, Claude Code, Cursor, or Windsurf).

</details>

### 2. Start Researching in Plain Language
Once your profile is set, simply talk to the agent—it studies the best-fitting markets across horizons, builds repeatable systematic strategies, stress-tests them through all 8 gates, and grows your portfolio over time:

- **Guided Onboarding & Market Discovery:**
  > *"Let's set up my trader profile and find which instruments and timeframes fit my goals best right now."*
- **Prop-Firm Day Trading:**
  > *"Study Gold (XAUUSD) across recent months and weeks and build a systematic intraday strategy that respects a strict 3% max drawdown limit."*
- **Crypto Systematic Trading:**
  > *"Profile BTCUSDT across timeframes, find where clean multi-day setup conditions repeat after fees and slippage, and battle-test it."*
- **Multi-Market Portfolio:**
  > *"Evaluate my approved strategies together as a portfolio and identify an uncorrelated market or regime to add next."*

### 3. Optional: Run in the Background & on System Startup
> [!TIP]
> If you want to let the engine run continuously in the background—and even automatically start up whenever your device reboots—simply tell your AI agent:
> *"Set up nujinSkills to run in the background and start automatically on system reboot."*

---

## 🤝 Contributing & Contributors

Contributions of all kinds—quantitative research tools, causal indicators, bug fixes, tests, and documentation—are welcome! Please read [`CONTRIBUTING.md`](CONTRIBUTING.md) before opening a pull request.

Every contributor whose pull request is merged is credited below:

<p align="center">
  <a href="https://github.com/nujinAI/nujinSkills/graphs/contributors">
    <img src="https://contrib.rocks/image?repo=nujinAI/nujinSkills" alt="nujinSkills contributors" />
  </a>
</p>

---

## 📜 License & Philosophy

`nujinSkills` is **free and open source**.

In an AI era where traditional labor is disappearing and a K-shaped economy widens the divide, financial markets should be accessible to everyone.

This is a project for the people—built to make the markets accessible to everyone through a complete, standardized framework. Retail participants do not lose money because markets are unnavigable; they lose because they lack access to a disciplined, standardized process. `nujinSkills` exists to put that process in everyone's hands.
