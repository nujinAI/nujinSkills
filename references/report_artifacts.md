# Visual HTML Report Artifacts Protocol

Whenever Nujin completes a substantial analytical, research, audit, or performance deliverable, it should present the user with a **self-contained, visual HTML report** alongside its concise text summary—so the user always has an immediately scannable, institutional-grade view of the work.

---

## 1. When to Generate an HTML Report

Always generate a visual HTML report for:

| Deliverable | Required Visuals & Sections |
|---|---|
| **Market Analysis & Edge Research** | Multi-horizon context (Months → Weeks → Recent Tape), volatility/ATR & friction feasibility gauge, return physics (autocorrelation / variance ratio), diurnal liquidity heatmap, and observed repeatable setup conditions. |
| **Strategy Backtest & 8-Gate Cynic Audit** | Executive verdict banner (`APPROVED` / `REJECTED`), In-Sample vs. Blind OOS KPI cards, **verbatim 8-Gate Cynic matrix**, equity curve & underwater drawdown chart, regime breakdown table, and trade R-multiple distribution. |
| **Trade & Autopsy Diagnostic Report** | In-Sample trade summary, win/loss & holding-bar distribution, fast-stop / friction / regime leak breakdown, and concrete structural remediation steps. |
| **Multi-Strategy Portfolio Report** | Strategy roster, correlation matrix heatmap, HRP allocation bars, blended equity/drawdown stats, diversification ratio, and regime coverage grid. |
| **Live / Paper Performance Report** | Active bot status, realized PnL & drawdown, open positions, trade log, and live-vs-backtest drift / slippage check. |

*(Skip HTML artifacts for simple Q&A, quick status checks, or minor code edits.)*

---

## 2. Engineering & Visual Standards (Agent-Agnostic)

1. **Single-File & Self-Contained:** Emit a single `.html` file with inline CSS and inline SVG charts (or zero-dependency canvas/SVG rendering) so it renders cleanly offline in any browser or IDE preview—no broken local asset links.
2. **100% Real Engine Data (Zero Mock/Fabricated Numbers):** Populate every KPI, chart series, trade row, and gate status strictly from actual tool outputs (`validate_hypothesis.py`, `run_backtest_audit.py`, `autopsy_strategy.py`, `evaluate_portfolio.py`, or live bot telemetry). Never invent placeholder curves or smooth over failed gates.
3. **Verbatim Audit Law Still Applies:** For any Cynic Audit, include the exact 8-Gate matrix and overall verdict both in the HTML report and verbatim in the chat reply.
4. **Clean Institutional Design:** High-contrast dark or light theme, tabular numerals (`font-variant-numeric: tabular-nums`), clear pass/fail color badges (`APPROVED` / `PASS` vs. `REJECTED` / `FAIL`), responsive grid cards, and concise executive takeaway at the top.

---

## 3. Where to Save & Present Reports

- **Host-Native Artifacts (Preferred when available):** If the host AI environment supports native HTML/UI artifacts (e.g., Antigravity artifacts, Claude Artifacts, or inline HTML preview), present the report directly through that artifact surface.
- **Portable Workspace File (Always safe fallback):** Save the report to `.nujin/reports/<YYYY-MM-DD>_<slug>.html` inside the **user's isolated plugin/workspace repository** (never inside the read-only `nujinSkills` directory) and share a clickable `file://` link.
