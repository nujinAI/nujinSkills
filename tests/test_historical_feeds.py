"""
Offline regression tests for core.data historical feed registry,
deep-cache readback in fetch_ohlcv, and SSOT bars_for_days integration.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pandas as pd
import pytest

import core.data as cd


@pytest.fixture
def isolated_market_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    mdir = tmp_path / "market"
    mdir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(cd, "MARKET_DIR", str(mdir))
    monkeypatch.setattr(cd, "CATALOG_PATH", str(mdir / "catalog.json"))
    return mdir


def _make_1m_candles(start_ts: int, count: int, step_sec: int = 60, base_price: float = 2000.0):
    rows = []
    for i in range(count):
        ts = start_ts + i * step_sec
        px = base_price + (i % 17) * 0.25
        rows.append(
            {
                "time": ts,
                "timestamp": ts,
                "open": px,
                "high": px + 0.5,
                "low": px - 0.5,
                "close": px + 0.1,
                "volume": 100.0 + (i % 5),
            }
        )
    return rows


def test_fetch_ohlcv_returns_merged_deep_cache_not_truncated_tv(isolated_market_dir: Path) -> None:
    # Seed 2,000 deep historical 15m bars on disk ending 2 hours ago
    now_sec = int(datetime.now(timezone.utc).timestamp())
    end_disk = ((now_sec - 7200) // 900) * 900
    start_disk = end_disk - 1999 * 900
    disk_df = pd.DataFrame(_make_1m_candles(start_disk, 2000, step_sec=900))
    csv_path = cd.get_market_dataset_path("OANDA:XAUUSD", "15m", check_legacy=False)
    disk_df.to_csv(csv_path, index=False)

    # Live TV returns only 8 newer bars
    tv_bars = _make_1m_candles(end_disk + 900, 8, step_sec=900, base_price=2100.0)
    with patch.object(cd, "fetch_candles_via_tv", return_value=tv_bars) as mock_tv:
        df = cd.fetch_ohlcv("OANDA:XAUUSD", timeframe="15m", count=1500, use_cache=True)

    mock_tv.assert_called_once()
    assert isinstance(df, pd.DataFrame)
    assert len(df) == 1500
    assert int(df["timestamp"].iloc[-1]) == tv_bars[-1]["timestamp"]
    assert int(df["timestamp"].iloc[0]) < tv_bars[0]["timestamp"]


def test_fetch_ohlcv_skips_tv_when_cache_fresh_and_sufficient(isolated_market_dir: Path) -> None:
    now_sec = int(datetime.now(timezone.utc).timestamp())
    latest_ts = (now_sec // 900) * 900
    start_ts = latest_ts - 999 * 900
    disk_df = pd.DataFrame(_make_1m_candles(start_ts, 1000, step_sec=900))
    csv_path = cd.get_market_dataset_path("OANDA:XAUUSD", "15m", check_legacy=False)
    disk_df.to_csv(csv_path, index=False)

    with patch.object(cd, "fetch_candles_via_tv", side_effect=AssertionError("TV should not be called")) as mock_tv:
        df = cd.fetch_ohlcv("OANDA:XAUUSD", timeframe="15m", count=500, use_cache=True)

    mock_tv.assert_not_called()
    assert len(df) == 500
    assert int(df["timestamp"].iloc[-1]) == latest_ts


def test_historical_feed_registry_priority_and_explicit_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    orig_registry = dict(cd.HISTORICAL_FEED_REGISTRY)
    monkeypatch.setattr(cd, "_PLUGIN_FEEDS_LOADED", True)
    try:
        class _DummyLow(cd.HistoricalFeedAdapter):
            name = "dummy_low"
            priority = 20

            def supports(self, symbol: str, timeframe: str = "1m") -> bool:
                return symbol == "OANDA:EURUSD"

        class _DummyHigh(cd.HistoricalFeedAdapter):
            name = "dummy_high"
            priority = 95

            def supports(self, symbol: str, timeframe: str = "1m") -> bool:
                return symbol == "OANDA:EURUSD"

        cd.register_historical_feed("dummy_low", _DummyLow())
        cd.register_historical_feed("dummy_high", _DummyHigh())

        chosen = cd.resolve_historical_feed("OANDA:EURUSD", "15m", source="auto", load_plugins=False)
        assert chosen.name == "dummy_high"

        explicit = cd.resolve_historical_feed("OANDA:EURUSD", "15m", source="dummy_low", load_plugins=False)
        assert explicit.name == "dummy_low"

        with pytest.raises(ValueError, match="Unknown historical feed"):
            cd.resolve_historical_feed("OANDA:EURUSD", "15m", source="nonexistent_source", load_plugins=False)
    finally:
        cd.HISTORICAL_FEED_REGISTRY.clear()
        cd.HISTORICAL_FEED_REGISTRY.update(orig_registry)


def test_sync_historical_data_resample_all_and_incremental(
    isolated_market_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    orig_registry = dict(cd.HISTORICAL_FEED_REGISTRY)
    monkeypatch.setattr(cd, "_PLUGIN_FEEDS_LOADED", True)
    recorded_windows = []

    class _Dummy1mFeed(cd.HistoricalFeedAdapter):
        name = "dummy_1m"
        priority = 120
        supports_ticks = False

        def supports(self, symbol: str, timeframe: str = "1m") -> bool:
            return True

        def fetch(self, symbol: str, timeframe: str, start_dt: datetime, end_dt: datetime, **kwargs: Any) -> pd.DataFrame:
            recorded_windows.append((start_dt, end_dt))
            s_sec = (int(start_dt.timestamp()) // 60) * 60
            e_sec = (int(end_dt.timestamp()) // 60) * 60
            step = 60
            # Emit up to 480 bars spanning end_dt - 8h .. end_dt (or full span on first call)
            count = min(2880, max(60, (e_sec - s_sec) // step + 1))
            base = e_sec - (count - 1) * step
            return pd.DataFrame(_make_1m_candles(base, count, step_sec=60))

    try:
        cd.register_historical_feed("dummy_1m", _Dummy1mFeed())
        report1 = cd.sync_historical_data(
            symbol="OANDA:XAUUSD",
            timeframe="15m",
            days=2,
            source="dummy_1m",
            resample_all=True,
            stitch_live_tail=False,
            incremental=True,
        )
        assert report1["source"] == "dummy_1m"
        for tf in ("1m", "5m", "15m", "30m", "1h", "4h", "1d"):
            assert tf in report1["timeframes"]
            assert report1["timeframes"][tf]["rows"] > 0

        catalog = cd.get_market_catalog()
        assert catalog["XAUUSD_15m"]["source"] == "historical:dummy_1m"

        # Seed an older start bar so incremental check recognizes full coverage and narrows start
        csv_1m = cd.get_market_dataset_path("OANDA:XAUUSD", "1m", check_legacy=False)
        df_1m = pd.read_csv(csv_1m)
        early_ts = int((datetime.now(timezone.utc) - timedelta(days=5)).timestamp())
        early_row = pd.DataFrame(_make_1m_candles(early_ts, 1, step_sec=60))
        pd.concat([early_row, df_1m], ignore_index=True).to_csv(csv_1m, index=False)

        report2 = cd.sync_historical_data(
            symbol="OANDA:XAUUSD",
            timeframe="15m",
            days=5,
            source="dummy_1m",
            resample_all=True,
            stitch_live_tail=False,
            incremental=True,
        )
        assert len(recorded_windows) == 2
        assert recorded_windows[1][0] > (datetime.now(timezone.utc) - timedelta(days=4))
        assert report2["timeframes"]["1m"]["rows"] >= report1["timeframes"]["1m"]["rows"]
    finally:
        cd.HISTORICAL_FEED_REGISTRY.clear()
        cd.HISTORICAL_FEED_REGISTRY.update(orig_registry)


def test_bars_for_days_ssot_in_validate_hypothesis() -> None:
    import tools.validate_hypothesis as vh

    assert cd.bars_for_days("5m", 90) > 15000
    assert vh._bars_for_days("5m", 90) == cd.bars_for_days("5m", 90)
    assert vh._bars_for_days("15m", 365) == cd.bars_for_days("15m", 365)
