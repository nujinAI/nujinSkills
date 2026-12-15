"""Regression tests for universal external-repo plugin discovery and loading."""

import json
import os
import sys

from server.plugin_loader import PluginManager
from server.services.strategy_loader import load_strategy_instance


def _make_external_plugin(root_dir, plugin_id="ext_user_repo", strat_name="ExtSampleStrat"):
    root_dir.mkdir(parents=True, exist_ok=True)
    (root_dir / "plugin.json").write_text(
        json.dumps(
            {
                "id": plugin_id,
                "name": "External User Repo",
                "version": "1.0.0",
                "tier": "CUSTOM",
            }
        ),
        encoding="utf-8",
    )

    # Strategy
    strat_dir = root_dir / "strategies"
    strat_dir.mkdir()
    (strat_dir / f"{strat_name}.py").write_text(
        f"""
import pandas as pd

class {strat_name}:
    symbol = "BTC/USDT"
    timeframe = "15m"

    def generate_signals(self, df: pd.DataFrame) -> pd.DataFrame:
        out = pd.DataFrame(index=df.index)
        out["entry_signal"] = 0
        out["stop_loss"] = 0.0
        out["target"] = 0.0
        return out
""",
        encoding="utf-8",
    )

    # Broker module (auto-imported by load_plugin_modules)
    brokers_dir = root_dir / "brokers"
    brokers_dir.mkdir()
    marker_file = root_dir / "broker_loaded.txt"
    (brokers_dir / "custom_broker.py").write_text(
        f"open({str(marker_file)!r}, 'w', encoding='utf-8').write('ok')\n",
        encoding="utf-8",
    )

    # Indicator module (auto-imported by load_plugin_modules)
    indicators_dir = root_dir / "indicators"
    indicators_dir.mkdir()
    ind_marker = root_dir / "indicator_loaded.txt"
    (indicators_dir / "custom_ind.py").write_text(
        f"open({str(ind_marker)!r}, 'w', encoding='utf-8').write('ok')\n",
        encoding="utf-8",
    )

    return strat_dir / f"{strat_name}.py", marker_file, ind_marker


def test_external_plugin_via_env_var_and_hyphenated_dir(tmp_path, monkeypatch):
    plugin_root = tmp_path / "my-trading-repo"
    strat_file, broker_marker, ind_marker = _make_external_plugin(
        plugin_root, plugin_id="my-trading-repo", strat_name="HyphenRepoStrat"
    )

    monkeypatch.setenv("NUJIN_PLUGIN_PATHS", str(plugin_root))

    plugins = PluginManager.get_all_plugins()
    matched = [p for p in plugins if p["id"] == "my-trading-repo"]
    assert len(matched) == 1
    assert matched[0]["strategy_count"] == 1
    assert matched[0]["brokers"] == ["custom_broker"]
    assert matched[0]["indicators"] == ["custom_ind"]

    # Auto-import brokers/ and indicators/ even for hyphenated external repos
    PluginManager.load_plugin_modules()
    assert broker_marker.is_file()
    assert ind_marker.is_file()

    # Strategy resolution by bare name AND by direct file path
    resolved = PluginManager.resolve_strategy_path("HyphenRepoStrat")
    assert resolved == str(strat_file)
    assert PluginManager.resolve_strategy_path(str(strat_file)) == str(strat_file)

    # Strategy instantiation via StrategyLoader
    inst = load_strategy_instance("HyphenRepoStrat")
    assert inst is not None
    assert inst.symbol == "BTC/USDT"

    inst_direct = load_strategy_instance(str(strat_file))
    assert inst_direct is not None
    assert inst_direct.timeframe == "15m"


def test_external_plugin_auto_discovered_from_cwd(tmp_path, monkeypatch):
    plugin_root = tmp_path / "cwd_user_workspace"
    strat_file, _, _ = _make_external_plugin(
        plugin_root, plugin_id="cwd_user_workspace", strat_name="CwdWorkspaceStrat"
    )

    monkeypatch.delenv("NUJIN_PLUGIN_PATHS", raising=False)
    monkeypatch.chdir(plugin_root)

    plugins = PluginManager.get_all_plugins()
    matched = [p for p in plugins if p["id"] == "cwd_user_workspace"]
    assert len(matched) == 1
    assert PluginManager.resolve_strategy_path("CwdWorkspaceStrat") == str(strat_file)

    # Deduplication: if also listed in NUJIN_PLUGIN_PATHS, still only appears once
    monkeypatch.setenv("NUJIN_PLUGIN_PATHS", str(plugin_root))
    plugins_dedup = [p for p in PluginManager.get_all_plugins() if p["id"] == "cwd_user_workspace"]
    assert len(plugins_dedup) == 1
