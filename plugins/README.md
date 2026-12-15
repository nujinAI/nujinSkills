# Nujin Plugin Interface (Isolated User & Extension Repos)

`nujinSkills` is designed to stay **read-only and cleanly upgradable**. All user-owned strategies, custom broker integrations, indicators, data feeds, and personal `.nujin/` memory (`trader_profile.md`, `market_journal.md`) should live in **your own separate repository** using the Nujin plugin structure.

## Standard Plugin / User-Repo Layout

```text
my-trading-repo/
├── plugin.json           # Minimal manifest: {"id": "my-trading", "name": "My Trading", "version": "1.0.0"}
├── .nujin/
│   ├── trader_profile.md # Your goals, risk limits, sessions, broker constraints
│   ├── market_journal.md # Living multi-horizon market notes & research log
│   └── reports/          # Generated visual HTML research, audit & performance reports
├── strategies/           # Your systematic strategy classes (*.py)
├── brokers/              # Optional custom broker adapters (auto-imported)
├── indicators/           # Optional custom causal indicators (auto-imported)
└── engine/               # Optional background services / data feeds (auto-imported)
```

## 3 Ways to Connect Your Plugin Repo (Zero Edits to `nujinSkills`)

1. **Auto-Discovery from Working Directory (Recommended):**  
   Run from inside your own repo containing `plugin.json`. `nujinSkills` automatically detects it, imports `brokers/`, `indicators/`, and `engine/`, and resolves all strategies in `strategies/`.
2. **Environment Variable (`NUJIN_PLUGIN_PATHS`):**  
   Point to one or more external plugin repos (separated by `:` on Linux/macOS or `;` on Windows):
   ```bash
   export NUJIN_PLUGIN_PATHS="/path/to/my-trading-repo:/path/to/extra-broker-plugin"
   ```
3. **Symlink inside `plugins/` (Optional Local Dev):**
   ```bash
   ln -s /path/to/my-trading-repo plugins/my-trading-repo
   ```
   All subfolders in `plugins/*` (except this file, `__init__.py`, and `.gitkeep`) are ignored by `.gitignore`.

Run `python tools/strategy_manager.py plugins` to confirm your repo and its strategies/brokers/indicators are active.
