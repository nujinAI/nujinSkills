"""
Offline regression tests for vendor-agnostic plugin hooks in nujinSkills:
  1. DATA_ENRICHER_REGISTRY priority, required=False no-op, required=True loud failure
  2. HistoricalFeedAdapter.on_sync_complete called during sync_historical_data
  3. StrategyContract.from_strategy extracts requires_enrichment & min_enrichment_tier
  4. BaseMarketDataProvider._notify_bar bar enricher sync (both [-1] and [-2] rollover)
  5. ProviderRegistry.register_provider_hook attaches to existing and future providers
  6. profile_market_microstructure invokes MARKET_PROFILER_EXTENSIONS cleanly
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict

import numpy as np
import pandas as pd
import pytest

import core.data as cd
import core.hypothesis_validator as hv
from core.execution_engine import StrategyContract
from server.providers.base import BaseMarketDataProvider, ProviderRegistry


def _make_sample_df(n: int = 80, step_sec: int = 900) -> pd.DataFrame:
    base_ts = 1_760_000_000
    rows = []
    for i in range(n):
        ts = base_ts + i * step_sec
        px = 2000.0 + (i % 9) * 0.5
        rows.append(
            {
                "time": ts,
                "timestamp": ts,
                "open": px,
                "high": px + 1.0,
                "low": px - 1.0,
                "close": px + 0.2,
                "volume": 100.0 + i,
            }
        )
    df = pd.DataFrame(rows)
    df.index = pd.to_datetime(df["timestamp"], unit="s", utc=True)
    df.index.name = "dt"
    return df


def test_data_enricher_registry_priority_and_loud_required_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    orig = dict(cd.DATA_ENRICHER_REGISTRY)
    monkeypatch.setattr(cd, "_PLUGIN_FEEDS_LOADED", True)
    try:
        cd.DATA_ENRICHER_REGISTRY.clear()
        df = _make_sample_df(20)

        # required=False with no matching enricher is a clean no-op
        res_noop = cd.enrich_market_dataframe(df, "OANDA:XAUUSD", "15m", required=False, load_plugins=False)
        assert res_noop.equals(df)

        # required=True with no matching enricher fails loudly
        with pytest.raises(RuntimeError, match="no registered MarketDataEnricher supports it"):
            cd.enrich_market_dataframe(df, "OANDA:XAUUSD", "15m", required=True, load_plugins=False)

        call_order = []

        class _LowEnricher(cd.MarketDataEnricher):
            name = "low_e"
            priority = 10

            def supports(self, symbol: str, timeframe: str = "15m") -> bool:
                return True

            def enrich(self, d: pd.DataFrame, symbol: str, timeframe: str, **kwargs: Any) -> pd.DataFrame:
                call_order.append("low_e")
                out = d.copy()
                if "tag" not in out.columns:
                    out["tag"] = "low"
                return out

        class _HighEnricher(cd.MarketDataEnricher):
            name = "high_e"
            priority = 90

            def supports(self, symbol: str, timeframe: str = "15m") -> bool:
                return True

            def enrich(self, d: pd.DataFrame, symbol: str, timeframe: str, **kwargs: Any) -> pd.DataFrame:
                call_order.append("high_e")
                out = d.copy()
                if "tag" not in out.columns:
                    out["tag"] = "high"
                return out

        cd.register_data_enricher("low_e", _LowEnricher())
        cd.register_data_enricher("high_e", _HighEnricher())
        listed = cd.list_data_enrichers(load_plugins=False)
        assert [x["name"] for x in listed] == ["high_e", "low_e"]

        res = cd.enrich_market_dataframe(df, "OANDA:XAUUSD", "15m", required=True, load_plugins=False)
        assert call_order == ["high_e", "low_e"]
        assert (res["tag"] == "high").all()
        assert res.index.equals(df.index)
    finally:
        cd.DATA_ENRICHER_REGISTRY.clear()
        cd.DATA_ENRICHER_REGISTRY.update(orig)


def test_historical_feed_on_sync_complete_hook(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    orig_reg = dict(cd.HISTORICAL_FEED_REGISTRY)
    monkeypatch.setattr(cd, "_PLUGIN_FEEDS_LOADED", True)
    mdir = tmp_path / "market"
    mdir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(cd, "MARKET_DIR", str(mdir))
    monkeypatch.setattr(cd, "CATALOG_PATH", str(mdir / "catalog.json"))

    hook_calls = []

    class _HookFeed(cd.HistoricalFeedAdapter):
        name = "hook_feed"
        priority = 120

        def supports(self, symbol: str, timeframe: str = "1m") -> bool:
            return True

        def fetch(self, symbol: str, timeframe: str, start_dt: datetime, end_dt: datetime, **kwargs: Any) -> pd.DataFrame:
            base = (int(end_dt.timestamp()) // 60) * 60 - 120 * 60
            return _make_sample_df(120, step_sec=60).assign(
                timestamp=[base + i * 60 for i in range(120)],
                time=[base + i * 60 for i in range(120)],
            )

        def on_sync_complete(self, symbol, base_timeframe, target_timeframes, df_base, **adapter_kwargs):
            hook_calls.append((symbol, base_timeframe, list(target_timeframes), len(df_base), adapter_kwargs))
            return {"custom_ext": True, "tfs": target_timeframes}

    try:
        cd.register_historical_feed("hook_feed", _HookFeed())
        report = cd.sync_historical_data(
            symbol="OANDA:XAUUSD",
            timeframe="15m",
            days=1,
            source="hook_feed",
            resample_all=True,
            stitch_live_tail=False,
            custom_opt=True,
        )
        assert len(hook_calls) == 1
        assert hook_calls[0][1] == "1m"
        assert "15m" in hook_calls[0][2]
        assert hook_calls[0][4]["custom_opt"] is True
        assert report["extensions"] == {"custom_ext": True, "tfs": ["1m", "5m", "15m", "30m", "1h", "4h", "1d"]}
    finally:
        cd.HISTORICAL_FEED_REGISTRY.clear()
        cd.HISTORICAL_FEED_REGISTRY.update(orig_reg)


def test_strategy_contract_enrichment_fields() -> None:
    class _PlainStrat:
        pass

    class _EnrichedStrat:
        requires_enrichment = True
        min_enrichment_tier = "Tier_One"

    c_plain = StrategyContract.from_strategy(_PlainStrat())
    assert c_plain.requires_enrichment is False
    assert c_plain.min_enrichment_tier is None

    c_enr = StrategyContract.from_strategy(_EnrichedStrat())
    assert c_enr.requires_enrichment is True
    assert c_enr.min_enrichment_tier == "tier_one"


def test_provider_bar_enricher_and_registry_hooks() -> None:
    class _DummyProvider(BaseMarketDataProvider):
        async def start(self) -> None:
            self.is_running = True

        async def stop(self) -> None:
            self.is_running = False

    orig_providers = dict(ProviderRegistry._providers)
    orig_hooks = list(ProviderRegistry._provider_hooks)
    try:
        ProviderRegistry._providers.clear()
        ProviderRegistry._provider_hooks.clear()

        p_existing = _DummyProvider("OANDA:XAUUSD", "1m")
        ProviderRegistry._providers["XAUUSD:1m"] = p_existing

        hooked = []

        def _hook(prov: BaseMarketDataProvider) -> None:
            hooked.append(prov)
            prov.register_bar_enricher(lambda b, sym, tf: {**b, "custom_metric": 42.0, "enrichment_tier": "tier_1"})

        ProviderRegistry.register_provider_hook(_hook)
        assert p_existing in hooked

        # Simulate TradingView rollover ordering where new bar is already appended at [-1] and closed bar is at [-2]
        bar_prev = {"time": 1000, "timestamp": 1000, "open": 10.0, "high": 11.0, "low": 9.0, "close": 10.5, "volume": 50.0}
        bar_next = {"time": 1060, "timestamp": 1060, "open": 10.5, "high": 10.6, "low": 10.4, "close": 10.5, "volume": 1.0}
        p_existing._candles = [dict(bar_prev), dict(bar_next)]

        notified = []
        p_existing.subscribe_bar(lambda b: notified.append(b))
        asyncio.run(p_existing._notify_bar(dict(bar_prev)))

        assert notified and notified[0]["custom_metric"] == 42.0
        assert p_existing._candles[0]["custom_metric"] == 42.0
        assert "custom_metric" not in p_existing._candles[1]

        # Newly created provider also receives registered hooks
        p_new = _DummyProvider("BINANCE:BTCUSDT", "5m")
        ProviderRegistry._providers["BTCUSDT:5m"] = p_new
        ProviderRegistry._run_provider_hooks(p_new)
        assert p_new in hooked
    finally:
        ProviderRegistry._providers.clear()
        ProviderRegistry._providers.update(orig_providers)
        ProviderRegistry._provider_hooks.clear()
        ProviderRegistry._provider_hooks.extend(orig_hooks)


def test_profiler_extension_invocation(monkeypatch: pytest.MonkeyPatch) -> None:
    orig_exts = list(hv.MARKET_PROFILER_EXTENSIONS)
    monkeypatch.setattr(cd, "_PLUGIN_FEEDS_LOADED", True)
    try:
        hv.MARKET_PROFILER_EXTENSIONS.clear()
        hv.register_profiler_extension(
            "dummy_ext",
            lambda df_is, sym, tf: {"bars": len(df_is), "sym": sym, "tf": tf},
        )
        df = _make_sample_df(60)
        prof = hv.profile_market_microstructure(df, "OANDA:XAUUSD", "15m")
        assert prof["extensions"]["dummy_ext"] == {"bars": 60, "sym": "OANDA:XAUUSD", "tf": "15m"}
    finally:
        hv.MARKET_PROFILER_EXTENSIONS.clear()
        hv.MARKET_PROFILER_EXTENSIONS.extend(orig_exts)
