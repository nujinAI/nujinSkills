"""Regression tests for strategy-owned dynamic_stop_loss SSOT and portfolio CLI."""
import os
import subprocess
import sys
import pandas as pd

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from core.execution_engine import StrategyContract, ratchet_stop_loss
from core.simulation import run_discrete_simulation


def test_strategy_contract_parses_dynamic_stop_loss():
    class StaticStrat:
        pass

    class DynamicStrat:
        dynamic_stop_loss = True

    assert StrategyContract.from_strategy(StaticStrat()).dynamic_stop_loss is False
    assert StrategyContract.from_strategy(DynamicStrat()).dynamic_stop_loss is True


def test_ratchet_stop_loss_long_and_short():
    # Long: tightens only when > current_sl and < reference_price
    assert ratchet_stop_loss(1, 95.0, 98.0, 102.0) == 98.0
    assert ratchet_stop_loss(1, 98.0, 97.0, 102.0) is None   # never loosens
    assert ratchet_stop_loss(1, 98.0, 103.0, 102.0) is None  # invalid side of price
    assert ratchet_stop_loss(1, 98.0, 0.0, 102.0) is None

    # Short: tightens only when < current_sl and > reference_price
    assert ratchet_stop_loss(-1, 105.0, 102.0, 98.0) == 102.0
    assert ratchet_stop_loss(-1, 102.0, 103.0, 98.0) is None  # never loosens
    assert ratchet_stop_loss(-1, 102.0, 97.0, 98.0) is None   # invalid side of price


def test_dynamic_stop_loss_ratchets_strategy_sl_and_never_loosens():
    idx = pd.date_range("2026-01-01", periods=6, freq="1h", tz="UTC")
    # Signal on bar 0 -> enters bar 1 open=100, initial SL=95, TP=120
    # Strategy writes its own stop_loss column on subsequent bars:
    # Bar 1 close=104, strategy SL=101 -> ratchets to 101
    # Bar 2 close=106, strategy SL=104 -> ratchets to 104
    # Bar 3 close=105, strategy SL=102 -> never loosens, stays 104
    # Bar 4 low=103.5 <= 104 -> exits at 104.0
    df = pd.DataFrame({
        "open":   [100.0, 100.0, 104.0, 106.0, 105.0, 103.5],
        "high":   [100.5, 104.5, 106.5, 106.2, 105.2, 104.0],
        "low":    [99.5,  99.5,  103.5, 104.5, 103.5, 103.0],
        "close":  [100.0, 104.0, 106.0, 105.0, 103.8, 103.2],
        "volume": [100.0] * 6,
    }, index=idx)
    signals = pd.DataFrame({
        "entry_signal": [1, 0, 0, 0, 0, 0],
        "stop_loss":    [95.0, 101.0, 104.0, 102.0, 0.0, 0.0],
        "target":       [120.0, 0.0, 0.0, 0.0, 0.0, 0.0],
    }, index=idx)

    # With dynamic_stop_loss=True: exits at tightened 104.0
    res_dyn = run_discrete_simulation(
        df=df,
        signals=signals,
        symbol="BTC/USDT",
        account_size=1000.0,
        dollar_risk_1r=10.0,
        friction_override={"spread_pct": 0.0, "fee_pct": 0.0, "slippage_pct": 0.0},
        dynamic_stop_loss=True,
    )
    assert len(res_dyn["trades"]) == 1
    assert res_dyn["trades"][0].exit_reason == "SL"
    assert res_dyn["trades"][0].exit_price == 104.0

    # With dynamic_stop_loss=False: ignores subsequent stop_loss values, stays open (SL=95 never hit)
    res_static = run_discrete_simulation(
        df=df,
        signals=signals,
        symbol="BTC/USDT",
        account_size=1000.0,
        dollar_risk_1r=10.0,
        friction_override={"spread_pct": 0.0, "fee_pct": 0.0, "slippage_pct": 0.0},
        dynamic_stop_loss=False,
    )
    assert len(res_static["trades"]) == 0


def test_evaluate_portfolio_cli_help():
    cli_path = os.path.join(ROOT, "tools", "evaluate_portfolio.py")
    proc = subprocess.run([sys.executable, cli_path, "--help"], capture_output=True, text=True)
    assert proc.returncode == 0
    assert "--strategies" in proc.stdout
