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


def test_fetch_ohlcv_auto_routes_to_plugin_feed_when_cache_short(
    isolated_market_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    orig_registry = dict(cd.HISTORICAL_FEED_REGISTRY)
    monkeypatch.setattr(cd, "_PLUGIN_FEEDS_LOADED", True)
    fetched_calls = []

    class _DeepPluginFeed(cd.HistoricalFeedAdapter):
        name = "deep_plugin"
        priority = 85

        def supports(self, symbol: str, timeframe: str = "1m") -> bool:
            return symbol == "OANDA:XAUUSD"

        def allows_live_tail_stitch(self, symbol: str) -> bool:
            return False

        def fetch(self, symbol: str, timeframe: str, start_dt: datetime, end_dt: datetime, **kwargs: Any) -> pd.DataFrame:
            fetched_calls.append((symbol, timeframe, start_dt, end_dt))
            now_s = (int(end_dt.timestamp()) // 900) * 900
            count = 10500
            return pd.DataFrame(_make_1m_candles(now_s - (count - 1) * 900, count, step_sec=900))

    try:
        cd.register_historical_feed("deep_plugin", _DeepPluginFeed())
        with patch.object(cd, "fetch_candles_via_tv", side_effect=AssertionError("TV should not be called")) as mock_tv:
            df = cd.fetch_ohlcv("OANDA:XAUUSD", timeframe="15m", count=3000, period="90d", use_cache=True)

        mock_tv.assert_not_called()
        assert len(fetched_calls) == 1
        assert len(df) == cd.bars_for_days("15m", 90)
    finally:
        cd.HISTORICAL_FEED_REGISTRY.clear()
        cd.HISTORICAL_FEED_REGISTRY.update(orig_registry)


def test_resolve_historical_feed_respects_supports_window_and_priority_for(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    orig_registry = dict(cd.HISTORICAL_FEED_REGISTRY)
    monkeypatch.setattr(cd, "_PLUGIN_FEEDS_LOADED", True)

    class _ShortWindowFeed(cd.HistoricalFeedAdapter):
        name = "short_feed"
        priority = 65

        def supports(self, symbol: str, timeframe: str = "1m") -> bool:
            return True

        def supports_window(self, symbol: str, timeframe: str = "1m", days: int | None = None) -> bool:
            return days is None or days <= 60

    class _DeepFallbackFeed(cd.HistoricalFeedAdapter):
        name = "deep_fallback"
        priority = 55

        def supports(self, symbol: str, timeframe: str = "1m") -> bool:
            return True

    try:
        cd.HISTORICAL_FEED_REGISTRY.clear()
        cd.register_historical_feed("short_feed", _ShortWindowFeed())
        cd.register_historical_feed("deep_fallback", _DeepFallbackFeed())

        assert cd.resolve_historical_feed("CME_MINI:ES1!", "30m", source="auto", load_plugins=False, days=30).name == "short_feed"
        assert cd.resolve_historical_feed("CME_MINI:ES1!", "30m", source="auto", load_plugins=False, days=90).name == "deep_fallback"
    finally:
        cd.HISTORICAL_FEED_REGISTRY.clear()
        cd.HISTORICAL_FEED_REGISTRY.update(orig_registry)


def test_sync_historical_data_replaces_basis_mismatched_cache_when_no_stitch(
    isolated_market_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    orig_registry = dict(cd.HISTORICAL_FEED_REGISTRY)
    monkeypatch.setattr(cd, "_PLUGIN_FEEDS_LOADED", True)

    # Seed old basis-mismatched cache at price 20000 with source="data_tool_backtest"
    now_s = (int(datetime.now(timezone.utc).timestamp()) // 1800) * 1800
    old_df = pd.DataFrame(_make_1m_candles(now_s - 9 * 1800, 10, step_sec=1800, base_price=20000.0))
    cd._save_canonical_and_legacy("CME_MINI:NQ1!", "30m", old_df, source="data_tool_backtest")

    class _ProxyNoStitchFeed(cd.HistoricalFeedAdapter):
        name = "proxy_cfd"
        priority = 95

        def supports(self, symbol: str, timeframe: str = "1m") -> bool:
            return True

        def allows_live_tail_stitch(self, symbol: str) -> bool:
            return False

        def fetch(self, symbol: str, timeframe: str, start_dt: datetime, end_dt: datetime, **kwargs: Any) -> pd.DataFrame:
            return pd.DataFrame(_make_1m_candles(now_s - 4 * 1800, 5, step_sec=1800, base_price=19800.0))

    try:
        cd.register_historical_feed("proxy_cfd", _ProxyNoStitchFeed())
        report = cd.sync_historical_data(
            symbol="CME_MINI:NQ1!",
            timeframe="30m",
            days=10,
            source="proxy_cfd",
            stitch_live_tail=True,
            incremental=True,
        )
        assert report["timeframes"]["30m"]["rows"] == 5
        csv_path = cd.get_market_dataset_path("CME_MINI:NQ1!", "30m", check_legacy=False)
        df_written = pd.read_csv(csv_path)
        assert df_written["close"].max() < 19900.0
    finally:
        cd.HISTORICAL_FEED_REGISTRY.clear()
        cd.HISTORICAL_FEED_REGISTRY.update(orig_registry)


def test_backtest_engine_respects_days_window_and_records_data_source() -> None:
    from core.analytics import compute_summary_metrics
    from server.services.backtest_engine import _derive_dataset_time_period

    now_s = int(datetime.now(timezone.utc).timestamp())
    df_c = pd.DataFrame(_make_1m_candles(now_s - 100 * 86400, 100, step_sec=86400))
    trades = [
        {"entry_time": now_s - 10 * 86400, "exit_time": now_s - 9 * 86400, "pnl_pct": 1.0, "pnl_dollars": 50.0},
        {"entry_time": now_s - 5 * 86400, "exit_time": now_s - 4 * 86400, "pnl_pct": 0.5, "pnl_dollars": 25.0},
    ]
    tp = _derive_dataset_time_period(df_c, trades, days=30, timeframe="1d", data_source="historical:custom_feed")
    assert tp["data_source"] == "historical:custom_feed"
    assert tp["requested_days"] == 30
    assert 29.0 <= tp["duration_days"] <= 31.0

    summary = compute_summary_metrics(trades, account_size=5000.0, time_info=tp, dsr=0.98, mdd_99=0.01)
    assert summary["data_source"] == "historical:custom_feed"
    assert summary["requested_days"] == 30


def test_progress_context_captures_sync_events_and_restores_state(
    isolated_market_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    orig_registry = dict(cd.HISTORICAL_FEED_REGISTRY)
    monkeypatch.setattr(cd, "_PLUGIN_FEEDS_LOADED", True)
    seen_events = []

    class _ProgressFeed(cd.HistoricalFeedAdapter):
        name = "progress_feed"
        priority = 95

        def supports(self, symbol: str, timeframe: str = "1m") -> bool:
            return True

        def allows_live_tail_stitch(self, symbol: str) -> bool:
            return False

        def fetch(self, symbol: str, timeframe: str, start_dt: datetime, end_dt: datetime, **kwargs: Any) -> pd.DataFrame:
            cd.emit_data_progress({"stage": "downloading", "source": self.name, "pct": 50, "detail": "Halfway"})
            now_s = (int(end_dt.timestamp()) // 900) * 900
            return pd.DataFrame(_make_1m_candles(now_s - 4 * 900, 5, step_sec=900))

    try:
        cd.register_historical_feed("progress_feed", _ProgressFeed())
        with cd.progress_context(seen_events.append):
            cd.sync_historical_data("OANDA:XAUUSD", timeframe="15m", days=2, source="progress_feed")

        stages = [ev["stage"] for ev in seen_events]
        assert stages == ["backfill_start", "downloading", "saving"]
        assert seen_events[1]["pct"] == 50

        # After exiting context, thread-local callback is restored to None
        extra = []
        cd.emit_data_progress({"stage": "after"})
        assert extra == []
        assert len(seen_events) == 3
    finally:
        cd.HISTORICAL_FEED_REGISTRY.clear()
        cd.HISTORICAL_FEED_REGISTRY.update(orig_registry)


# ─────────────────────────────────────────────────────────────────────────────
# Built-in Open-Source Multi-Year OHLCV Feeds (Dukascopy, BinanceDeep, YFinance)
# ─────────────────────────────────────────────────────────────────────────────

def _build_candle_bi5(records) -> bytes:
    import lzma
    import struct

    buf = bytearray()
    for offset_s, o, c, l, h, vol in records:
        buf.extend(struct.pack(">IIIIIf", offset_s, o, c, l, h, vol))
    return lzma.compress(bytes(buf))


class _FakeHttpResponse:
    def __init__(self, status_code: int = 200, content: bytes = b""):
        self.status_code = status_code
        self.content = content

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


class _FakeHttpSession:
    def __init__(self, routes: dict[str, _FakeHttpResponse]):
        self.routes = routes
        self.calls: list[str] = []

    def get(self, url: str, timeout: float = 20.0):
        self.calls.append(url)
        if url in self.routes:
            return self.routes[url]
        for key, resp in self.routes.items():
            if key in url:
                return resp
        return _FakeHttpResponse(status_code=404, content=b"")


def test_builtin_opensource_feeds_registered_and_auto_routed() -> None:
    names = {item["name"] for item in cd.list_historical_feeds(load_plugins=False)}
    for expected in ("dukascopy", "binance_deep", "yfinance", "tradingview"):
        assert expected in names

    # Window-aware auto-routing without any external plugins
    assert cd.resolve_historical_feed("OANDA:XAUUSD", "15m", source="auto", load_plugins=False, days=90).name == "dukascopy"
    assert cd.resolve_historical_feed("BINANCE:BTCUSDT", "5m", source="auto", load_plugins=False, days=90).name == "binance_deep"
    assert cd.resolve_historical_feed("CME_MINI:ES1!", "30m", source="auto", load_plugins=False, days=30).name == "yfinance"

    es_90 = cd.resolve_historical_feed("CME_MINI:ES1!", "30m", source="auto", load_plugins=False, days=90)
    assert es_90.name == "dukascopy"
    assert es_90.allows_live_tail_stitch("CME_MINI:ES1!") is False


def test_builtin_dukascopy_bi5_decoder_mid_merge_and_loud_errors(tmp_path: Path) -> None:
    import datetime as dt
    import lzma
    import core.historical_feeds as hf

    base_sec = int(dt.datetime(2026, 11, 25, tzinfo=dt.timezone.utc).timestamp())
    bid_bi5 = _build_candle_bi5(
        [
            (0, 3500000, 3502000, 3499000, 3503000, 0.25),
            (60, 3502000, 3502000, 3502000, 3502000, 0.0),  # flat filler -> skipped
            (120, 3502000, 3504000, 3501000, 3505000, 0.30),
        ]
    )
    ask_bi5 = _build_candle_bi5(
        [
            (0, 3500400, 3502400, 3499400, 3503400, 0.25),
            (120, 3502400, 3504400, 3501400, 3505400, 0.30),
        ]
    )
    bid_url = "https://datafeed.dukascopy.com/datafeed/XAUUSD/2026/10/25/BID_candles_min_1.bi5"
    ask_url = "https://datafeed.dukascopy.com/datafeed/XAUUSD/2026/10/25/ASK_candles_min_1.bi5"
    sess = _FakeHttpSession({bid_url: _FakeHttpResponse(200, bid_bi5), ask_url: _FakeHttpResponse(200, ask_bi5)})
    fetcher = hf._PoliteHttpFetcher(min_interval_s=0.0, max_attempts=2, session_factory=lambda: sess)
    adapter = hf.DukascopyCandleAdapter(cache_dir=tmp_path / "dcache", max_workers=1, fetcher=fetcher)

    start_dt = dt.datetime(2026, 11, 25, 0, 0, tzinfo=dt.timezone.utc)
    end_dt = dt.datetime(2026, 11, 25, 23, 59, tzinfo=dt.timezone.utc)
    df = adapter.fetch("OANDA:XAUUSD", "1m", start_dt, end_dt, price_mode="mid")

    assert len(df) == 2
    assert int(df["timestamp"].iloc[0]) == base_sec
    assert int(df["timestamp"].iloc[1]) == base_sec + 120
    assert df["open"].iloc[0] == pytest.approx(3500.2)
    assert df["high"].iloc[0] == pytest.approx(3503.2)
    assert df["low"].iloc[0] == pytest.approx(3499.2)
    assert df["close"].iloc[0] == pytest.approx(3502.2)

    # Loud errors on plugin-only flags, corrupt payloads, unknown instruments, and HTTP 503 exhaustion
    with pytest.raises(ValueError, match="from-ticks"):
        adapter.fetch("OANDA:XAUUSD", "1m", start_dt, end_dt, from_ticks=True)
    with pytest.raises(ValueError, match="with-orderflow"):
        adapter.fetch("OANDA:XAUUSD", "1m", start_dt, end_dt, with_orderflow=True)
    with pytest.raises(ValueError, match="Corrupt Dukascopy"):
        hf.decode_dukascopy_candle_bi5(lzma.compress(b"12345"), base_sec, 1000.0)
    with pytest.raises(ValueError, match="not mapped"):
        hf.resolve_dukascopy_instrument("UNKNOWN:FOOBAR")

    err_sess = _FakeHttpSession({"datafeed.dukascopy.com": _FakeHttpResponse(503, b"busy")})
    err_fetcher = hf._PoliteHttpFetcher(min_interval_s=0.0, max_attempts=1, session_factory=lambda: err_sess)
    with pytest.raises(RuntimeError, match="HTTP 503"):
        err_fetcher.fetch_bytes("https://datafeed.dukascopy.com/test.bi5")


def test_builtin_binance_deep_paginated_ohlcv_and_loud_orderflow_error() -> None:
    import datetime as dt
    import json
    import core.historical_feeds as hf

    t0 = int(dt.datetime(2026, 11, 25, 0, 0, tzinfo=dt.timezone.utc).timestamp() * 1000)
    payload = json.dumps(
        [
            [t0, "90000.0", "90100.0", "89900.0", "90050.0", "10.0", t0 + 59999, "900500.0", 25, "6.5", "0", "0"],
            [t0 + 60000, "90050.0", "90200.0", "90000.0", "90150.0", "12.0", t0 + 119999, "1081800.0", 30, "7.0", "0", "0"],
        ]
    ).encode("utf-8")
    sess = _FakeHttpSession({"api.binance.com/api/v3/klines": _FakeHttpResponse(200, payload)})
    fetcher = hf._PoliteHttpFetcher(min_interval_s=0.0, max_attempts=2, session_factory=lambda: sess)
    adapter = hf.BinanceDeepAdapter(fetcher=fetcher)

    start_dt = dt.datetime(2026, 11, 25, 0, 0, tzinfo=dt.timezone.utc)
    end_dt = dt.datetime(2026, 11, 25, 0, 5, tzinfo=dt.timezone.utc)
    df = adapter.fetch("BINANCE:BTCUSDT", "1m", start_dt, end_dt)
    assert len(df) == 2
    assert df["close"].iloc[-1] == pytest.approx(90150.0)

    with pytest.raises(ValueError, match="with-orderflow"):
        adapter.fetch("BINANCE:BTCUSDT", "1m", start_dt, end_dt, with_orderflow=True)


def test_builtin_yfinance_symbol_mapping_and_depth_guard() -> None:
    import datetime as dt
    import core.historical_feeds as hf

    adapter = hf.YahooFinanceAdapter()
    assert adapter.supports("CME_MINI:ES1!")
    assert adapter.supports("AMEX:SPY")
    assert adapter._resolve_yf_symbol("CME_MINI:ES1!") == "ES=F"
    assert adapter._resolve_yf_symbol("NASDAQ:QQQ") == "QQQ"
    assert adapter.supports_window("CME_MINI:ES1!", "15m", days=60) is True
    assert adapter.supports_window("CME_MINI:ES1!", "15m", days=90) is False

    start_dt = dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc)
    end_dt = dt.datetime(2026, 6, 1, tzinfo=dt.timezone.utc)
    with pytest.raises(ValueError, match="caps '15m' history at 60 days"):
        adapter.fetch("AMEX:SPY", "15m", start_dt, end_dt)
