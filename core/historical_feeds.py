"""
core/historical_feeds.py
─────────────────────────────────────────────────────────────────────────────
Built-in Open-Source Multi-Year Historical OHLCV Data Feed Adapters.

Registered into `core.data.HISTORICAL_FEED_REGISTRY` at import time so every
NujinSkills installation can backtest multi-year history without a TradingView
Pro account or paid API keys:
  - `binance_deep`: Paginated Binance Spot REST klines (multi-year crypto OHLCV)
  - `dukascopy`:    Multi-year Dukascopy `.bi5` 1m/1h candles (FX, Metals, Index/Oil CFDs)
  - `yfinance`:     Yahoo Finance OHLCV for equities, ETFs (SPY/QQQ), and futures

Plugins may extend or override any adapter (for example, to add tick-level
archives or orderflow enrichment) via `core.data.register_historical_feed()`.
"""

from __future__ import annotations

import datetime as dt
import json
import logging
import lzma
import os
import random
import struct
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd
import requests

from .data import (
    MARKET_DIR,
    HistoricalFeedAdapter,
    _normalize_ohlcv_df,
    _resample_ohlcv_df,
    _timeframe_to_seconds,
    emit_data_progress,
    register_historical_feed,
    resolve_market_symbol,
)

logger = logging.getLogger("HistoricalFeeds")

DEFAULT_DUKASCOPY_CACHE_DIR = Path(MARKET_DIR) / "dukascopy_cache"

_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

# Verified Dukascopy binary candle format:
#   Candle (.bi5): >IIIIIf -> offset_sec, open, close, low, high, volume (24 bytes)
_CANDLE_STRUCT = struct.Struct(">IIIIIf")

_DUKA_CANDLE_MIN_URL = (
    "https://datafeed.dukascopy.com/datafeed/{inst}/{year}/{month0:02d}/{day:02d}/"
    "{side}_candles_min_1.bi5"
)
_DUKA_CANDLE_HOUR_URL = (
    "https://datafeed.dukascopy.com/datafeed/{inst}/{year}/{month0:02d}/"
    "{side}_candles_hour_1.bi5"
)

_FX_CCYS = {"EUR", "GBP", "AUD", "NZD", "CAD", "CHF", "USD", "JPY"}

# Canonical symbol -> (dukascopy_instrument_id, integer_point_divisor)
DUKASCOPY_INSTRUMENTS: Dict[str, Tuple[str, float]] = {
    "OANDA:XAUUSD": ("XAUUSD", 1000.0),
    "OANDA:XAGUSD": ("XAGUSD", 1000.0),
    "OANDA:EURUSD": ("EURUSD", 100000.0),
    "OANDA:GBPUSD": ("GBPUSD", 100000.0),
    "OANDA:AUDUSD": ("AUDUSD", 100000.0),
    "OANDA:NZDUSD": ("NZDUSD", 100000.0),
    "OANDA:USDCAD": ("USDCAD", 100000.0),
    "OANDA:USDCHF": ("USDCHF", 100000.0),
    "OANDA:EURGBP": ("EURGBP", 100000.0),
    "OANDA:EURCHF": ("EURCHF", 100000.0),
    "OANDA:EURAUD": ("EURAUD", 100000.0),
    "OANDA:EURCAD": ("EURCAD", 100000.0),
    "OANDA:GBPAUD": ("GBPAUD", 100000.0),
    "OANDA:GBPCAD": ("GBPCAD", 100000.0),
    "OANDA:USDJPY": ("USDJPY", 1000.0),
    "OANDA:EURJPY": ("EURJPY", 1000.0),
    "OANDA:GBPJPY": ("GBPJPY", 1000.0),
    "OANDA:AUDJPY": ("AUDJPY", 1000.0),
    "OANDA:CADJPY": ("CADJPY", 1000.0),
    "OANDA:CHFJPY": ("CHFJPY", 1000.0),
    "TVC:USOIL": ("LIGHTCMDUSD", 1000.0),
    "TVC:UKOIL": ("BRENTCMDUSD", 1000.0),
}

# Explicit opt-in Dukascopy IDs (accessible via raw Dukascopy ticker or --instrument-id)
DUKASCOPY_OPTIN_INSTRUMENTS: Dict[str, Tuple[str, float]] = {
    "XAUUSD": ("XAUUSD", 1000.0),
    "XAGUSD": ("XAGUSD", 1000.0),
    "USA500IDXUSD": ("USA500IDXUSD", 1000.0),
    "USATECHIDXUSD": ("USATECHIDXUSD", 1000.0),
    "USA30IDXUSD": ("USA30IDXUSD", 1000.0),
    "DEUIDXEUR": ("DEUIDXEUR", 1000.0),
    "GBRIDXGBP": ("GBRIDXGBP", 1000.0),
    "JPNIDXJPY": ("JPNIDXJPY", 1000.0),
    "LIGHTCMDUSD": ("LIGHTCMDUSD", 1000.0),
    "BRENTCMDUSD": ("BRENTCMDUSD", 1000.0),
}

# Deep CFD equivalents for CME/COMEX futures when requested window exceeds shorter futures feeds
DUKASCOPY_CFD_PROXY_INSTRUMENTS: Dict[str, Tuple[str, float]] = {
    "CME_MINI:ES1!": ("USA500IDXUSD", 1000.0),
    "CME_MINI:NQ1!": ("USATECHIDXUSD", 1000.0),
    "CME_MINI:YM1!": ("USA30IDXUSD", 1000.0),
    "COMEX:GC1!": ("XAUUSD", 1000.0),
}


def resolve_dukascopy_instrument(
    symbol: str,
    instrument_id: Optional[str] = None,
    point_divisor: Optional[float] = None,
) -> Tuple[str, float]:
    """
    Resolves a canonical Nujin symbol (or explicit Dukascopy instrument ID) to
    `(dukascopy_id, point_divisor)`. Fails loudly if unknown and no divisor provided.
    """
    if instrument_id:
        inst = instrument_id.strip().upper()
        if point_divisor is not None:
            div = float(point_divisor)
            if div <= 0:
                raise ValueError(f"point_divisor must be positive, got {point_divisor}")
            return inst, div
        if inst in DUKASCOPY_OPTIN_INSTRUMENTS:
            return DUKASCOPY_OPTIN_INSTRUMENTS[inst]
        for mapped_inst, mapped_div in DUKASCOPY_INSTRUMENTS.values():
            if mapped_inst == inst:
                return mapped_inst, mapped_div
        if len(inst) == 6 and inst.isalpha() and inst[:3] in _FX_CCYS and inst[3:] in _FX_CCYS:
            return inst, (1000.0 if inst.endswith("JPY") else 100000.0)
        raise ValueError(
            f"Unknown Dukascopy instrument '{instrument_id}' without --point-divisor. "
            "Pass --point-divisor explicitly (e.g. 1000 or 100000)."
        )

    resolved = resolve_market_symbol(symbol)
    if resolved in DUKASCOPY_INSTRUMENTS:
        inst, div = DUKASCOPY_INSTRUMENTS[resolved]
        return inst, (float(point_divisor) if point_divisor is not None else div)

    if resolved in DUKASCOPY_CFD_PROXY_INSTRUMENTS:
        inst, div = DUKASCOPY_CFD_PROXY_INSTRUMENTS[resolved]
        return inst, (float(point_divisor) if point_divisor is not None else div)

    ticker = resolved.split(":", 1)[1] if ":" in resolved else resolved
    if ticker in DUKASCOPY_OPTIN_INSTRUMENTS:
        inst, div = DUKASCOPY_OPTIN_INSTRUMENTS[ticker]
        return inst, (float(point_divisor) if point_divisor is not None else div)

    if len(ticker) == 6 and ticker.isalpha() and ticker[:3] in _FX_CCYS and ticker[3:] in _FX_CCYS:
        div = 1000.0 if ticker.endswith("JPY") else 100000.0
        return ticker, (float(point_divisor) if point_divisor is not None else div)

    if point_divisor is not None:
        div = float(point_divisor)
        if div <= 0:
            raise ValueError(f"point_divisor must be positive, got {point_divisor}")
        return ticker, div

    raise ValueError(
        f"Symbol '{symbol}' ({resolved}) is not mapped to a verified Dukascopy instrument. "
        "Pass --instrument-id and --point-divisor explicitly if Dukascopy carries it."
    )


def decode_dukascopy_candle_bi5(
    raw_bytes: bytes,
    base_epoch_sec: int,
    point_divisor: float,
) -> pd.DataFrame:
    """Decompresses and decodes a Dukascopy candle `.bi5` payload (`>IIIIIf`)."""
    if not raw_bytes:
        return pd.DataFrame(columns=["timestamp", "open", "high", "low", "close", "volume"])
    if point_divisor <= 0:
        raise ValueError(f"point_divisor must be positive, got {point_divisor}")

    data = lzma.decompress(raw_bytes)
    if len(data) == 0:
        return pd.DataFrame(columns=["timestamp", "open", "high", "low", "close", "volume"])
    if len(data) % _CANDLE_STRUCT.size != 0:
        raise ValueError(
            f"Corrupt Dukascopy candle .bi5 payload: {len(data)} bytes is not a multiple of {_CANDLE_STRUCT.size}."
        )

    n = len(data) // _CANDLE_STRUCT.size
    rows: List[Tuple[int, float, float, float, float, float]] = []
    inv_div = 1.0 / float(point_divisor)
    for i in range(n):
        offset_sec, o_raw, c_raw, l_raw, h_raw, vol = _CANDLE_STRUCT.unpack_from(data, i * _CANDLE_STRUCT.size)
        if vol <= 0.0 or o_raw == 0:
            continue
        ts = int(base_epoch_sec) + int(offset_sec)
        rows.append(
            (
                ts,
                o_raw * inv_div,
                h_raw * inv_div,
                l_raw * inv_div,
                c_raw * inv_div,
                float(vol),
            )
        )
    if not rows:
        return pd.DataFrame(columns=["timestamp", "open", "high", "low", "close", "volume"])
    df = pd.DataFrame(rows, columns=["timestamp", "open", "high", "low", "close", "volume"])
    return df.sort_values("timestamp").drop_duplicates(subset=["timestamp"], keep="last").reset_index(drop=True)


class _PoliteHttpFetcher:
    """Thread-safe throttled HTTP fetcher with retry/backoff and optional disk caching."""

    def __init__(
        self,
        min_interval_s: float = 0.12,
        max_attempts: int = 6,
        timeout_s: float = 20.0,
        session_factory: Optional[Callable[[], requests.Session]] = None,
    ):
        self.min_interval_s = float(min_interval_s)
        self.max_attempts = int(max_attempts)
        self.timeout_s = float(timeout_s)
        self._session_factory = session_factory
        self._tls = threading.local()
        self._throttle_lock = threading.Lock()
        self._next_allowed = 0.0

    def _get_session(self) -> requests.Session:
        if not hasattr(self._tls, "session"):
            if self._session_factory is not None:
                self._tls.session = self._session_factory()
            else:
                sess = requests.Session()
                sess.headers.update({"User-Agent": _USER_AGENT})
                self._tls.session = sess
        return self._tls.session

    def _wait_turn(self) -> None:
        if self.min_interval_s <= 0:
            return
        while True:
            with self._throttle_lock:
                now = time.monotonic()
                wait = self._next_allowed - now
                if wait <= 0:
                    self._next_allowed = now + self.min_interval_s
                    return
            time.sleep(wait)

    def fetch_bytes(self, url: str, cache_path: Optional[Path] = None, cache_mutable: bool = False) -> bytes:
        if cache_path is not None and not cache_mutable and cache_path.exists():
            return cache_path.read_bytes()

        last_err: Optional[Exception] = None
        for attempt in range(1, self.max_attempts + 1):
            try:
                self._wait_turn()
                resp = self._get_session().get(url, timeout=self.timeout_s)
                if resp.status_code == 404:
                    return b""
                if resp.status_code in (403, 429, 500, 502, 503, 504):
                    last_err = RuntimeError(f"HTTP {resp.status_code} from {url}")
                    if attempt < self.max_attempts:
                        backoff = min(30.0, (1.5 ** attempt) + random.uniform(0.05, 0.45))
                        time.sleep(backoff)
                        continue
                    raise last_err
                resp.raise_for_status()
                payload = resp.content or b""
                if cache_path is not None and not cache_mutable and payload:
                    cache_path.parent.mkdir(parents=True, exist_ok=True)
                    tmp = cache_path.with_suffix(f".{os.getpid()}.tmp")
                    tmp.write_bytes(payload)
                    os.replace(tmp, cache_path)
                return payload
            except requests.RequestException as exc:
                last_err = exc
                if attempt < self.max_attempts:
                    backoff = min(30.0, (1.5 ** attempt) + random.uniform(0.05, 0.45))
                    time.sleep(backoff)
                    continue
                raise RuntimeError(
                    f"HTTP download failed after {self.max_attempts} attempts for {url}: {exc}"
                ) from exc

        raise RuntimeError(
            f"HTTP download exhausted {self.max_attempts} attempts for {url}: {last_err}"
        )


def _iter_utc_days(start_dt: dt.datetime, end_dt: dt.datetime) -> List[dt.date]:
    cur = start_dt.astimezone(dt.timezone.utc).date()
    end_d = end_dt.astimezone(dt.timezone.utc).date()
    days: List[dt.date] = []
    while cur <= end_d:
        if cur.weekday() != 5:  # Saturday market closed
            days.append(cur)
        cur += dt.timedelta(days=1)
    return days


def _iter_utc_months(start_dt: dt.datetime, end_dt: dt.datetime) -> List[Tuple[int, int]]:
    cur = start_dt.astimezone(dt.timezone.utc).date().replace(day=1)
    end_d = end_dt.astimezone(dt.timezone.utc).date().replace(day=1)
    months: List[Tuple[int, int]] = []
    while cur <= end_d:
        months.append((cur.year, cur.month))
        if cur.month == 12:
            cur = dt.date(cur.year + 1, 1, 1)
        else:
            cur = dt.date(cur.year, cur.month + 1, 1)
    return months


def _combine_bid_ask_candles(bid_df: pd.DataFrame, ask_df: pd.DataFrame, price_mode: str = "mid") -> pd.DataFrame:
    if price_mode == "bid":
        return bid_df
    if price_mode == "ask":
        return ask_df
    if bid_df.empty:
        return ask_df
    if ask_df.empty:
        return bid_df

    merged = pd.merge(
        bid_df,
        ask_df,
        on="timestamp",
        how="inner",
        suffixes=("_bid", "_ask"),
    )
    if merged.empty:
        return bid_df
    return pd.DataFrame(
        {
            "timestamp": merged["timestamp"].astype(np.int64),
            "open": (merged["open_bid"] + merged["open_ask"]) * 0.5,
            "high": (merged["high_bid"] + merged["high_ask"]) * 0.5,
            "low": (merged["low_bid"] + merged["low_ask"]) * 0.5,
            "close": (merged["close_bid"] + merged["close_ask"]) * 0.5,
            "volume": (merged["volume_bid"] + merged["volume_ask"]) * 0.5,
        }
    )


def _collect_futures_with_progress(
    futs: Dict[Any, Any],
    source_name: str,
    inst: str,
    unit_label: str,
    transform: Optional[Callable[[pd.DataFrame], pd.DataFrame]] = None,
) -> List[pd.DataFrame]:
    """Collects completed future DataFrames while emitting throttled progress updates."""
    total = len(futs)
    if total == 0:
        return []
    parts: List[pd.DataFrame] = []
    done = 0
    last_emit = 0.0
    for fut in as_completed(futs):
        df_item = fut.result()
        done += 1
        if df_item is not None and not df_item.empty:
            parts.append(transform(df_item) if transform is not None else df_item)
        now = time.monotonic()
        if done == total or (now - last_emit) >= 0.35:
            last_emit = now
            pct = int((done * 100) / max(1, total))
            emit_data_progress(
                {
                    "stage": "downloading",
                    "source": source_name,
                    "completed": done,
                    "total": total,
                    "pct": pct,
                    "detail": f"Downloading {inst} via {source_name} ({done}/{total} {unit_label})...",
                }
            )
    return parts


class DukascopyCandleAdapter(HistoricalFeedAdapter):
    """Multi-year Dukascopy `.bi5` OHLCV candle backfill adapter (FX, Metals, CFDs)."""

    name = "dukascopy"
    priority = 80
    description = "Dukascopy multi-year .bi5 candles (FX, Metals, Index/Oil CFDs) — free, no API key."
    supports_ticks = False

    def __init__(
        self,
        cache_dir: Optional[Path] = None,
        max_workers: int = 6,
        fetcher: Optional[_PoliteHttpFetcher] = None,
    ):
        self.cache_dir = Path(cache_dir) if cache_dir else DEFAULT_DUKASCOPY_CACHE_DIR
        self.max_workers = max(1, int(max_workers))
        self._fetcher = fetcher or _PoliteHttpFetcher(min_interval_s=0.05)

    def supports(self, symbol: str, timeframe: str = "1m") -> bool:
        try:
            resolve_dukascopy_instrument(symbol)
            return True
        except ValueError:
            return False

    def priority_for(self, symbol: str, timeframe: str = "1m", days: Optional[int] = None) -> int:
        resolved = resolve_market_symbol(symbol)
        if resolved in DUKASCOPY_CFD_PROXY_INSTRUMENTS:
            return 55
        return self.priority

    def allows_live_tail_stitch(self, symbol: str) -> bool:
        return resolve_market_symbol(symbol) not in DUKASCOPY_CFD_PROXY_INSTRUMENTS

    def _fetch_day_1m(self, inst: str, divisor: float, day: dt.date, price_mode: str, today_utc: dt.date) -> pd.DataFrame:
        base_sec = int(dt.datetime(day.year, day.month, day.day, tzinfo=dt.timezone.utc).timestamp())
        mutable = day >= (today_utc - dt.timedelta(days=1))
        sides = ("BID", "ASK") if price_mode == "mid" else (price_mode.upper(),)
        per_side: Dict[str, pd.DataFrame] = {}
        for side in sides:
            url = _DUKA_CANDLE_MIN_URL.format(
                inst=inst, year=day.year, month0=day.month - 1, day=day.day, side=side
            )
            cpath = self.cache_dir / inst / f"{day.year}" / f"{day.month - 1:02d}" / f"{day.day:02d}" / f"{side}_candles_min_1.bi5"
            raw = self._fetcher.fetch_bytes(url, cache_path=cpath, cache_mutable=mutable)
            per_side[side] = decode_dukascopy_candle_bi5(raw, base_sec, divisor)
        if price_mode == "mid":
            return _combine_bid_ask_candles(per_side["BID"], per_side["ASK"], "mid")
        return per_side[sides[0]]

    def _fetch_month_1h(self, inst: str, divisor: float, year: int, month: int, price_mode: str) -> pd.DataFrame:
        base_sec = int(dt.datetime(year, month, 1, tzinfo=dt.timezone.utc).timestamp())
        sides = ("BID", "ASK") if price_mode == "mid" else (price_mode.upper(),)
        per_side: Dict[str, pd.DataFrame] = {}
        for side in sides:
            url = _DUKA_CANDLE_HOUR_URL.format(
                inst=inst, year=year, month0=month - 1, side=side
            )
            cpath = self.cache_dir / inst / f"{year}" / f"{month - 1:02d}" / f"{side}_candles_hour_1.bi5"
            raw = self._fetcher.fetch_bytes(url, cache_path=cpath, cache_mutable=False)
            per_side[side] = decode_dukascopy_candle_bi5(raw, base_sec, divisor)
        if price_mode == "mid":
            return _combine_bid_ask_candles(per_side["BID"], per_side["ASK"], "mid")
        return per_side[sides[0]]

    def _fetch_candle_ohlcv(
        self,
        symbol: str,
        timeframe: str,
        start_dt: dt.datetime,
        end_dt: dt.datetime,
        **kwargs: Any,
    ) -> pd.DataFrame:
        step_sec = _timeframe_to_seconds(timeframe)
        price_mode = str(kwargs.get("price_mode") or "bid").lower().strip()
        if price_mode not in ("mid", "bid", "ask"):
            raise ValueError(f"Unsupported price_mode '{price_mode}'. Choose mid, bid, or ask.")

        inst, divisor = resolve_dukascopy_instrument(
            symbol,
            instrument_id=kwargs.get("instrument_id"),
            point_divisor=kwargs.get("point_divisor"),
        )
        start_utc = start_dt.astimezone(dt.timezone.utc)
        end_utc = end_dt.astimezone(dt.timezone.utc)
        today_utc = dt.datetime.now(dt.timezone.utc).date()
        current_ym = (today_utc.year, today_utc.month)

        parts: List[pd.DataFrame] = []
        if step_sec >= 3600 and step_sec % 3600 == 0:
            # Fast path: completed past months via monthly 1h archive + current month via daily 1m
            months = _iter_utc_months(start_utc, end_utc)
            past_months = [ym for ym in months if ym < current_ym]
            if past_months:
                with ThreadPoolExecutor(max_workers=self.max_workers) as pool:
                    futs = {pool.submit(self._fetch_month_1h, inst, divisor, y, m, price_mode): (y, m) for y, m in past_months}
                    parts.extend(_collect_futures_with_progress(futs, self.name, inst, "months"))
            if current_ym in months:
                cur_month_start = max(start_utc, dt.datetime(current_ym[0], current_ym[1], 1, tzinfo=dt.timezone.utc))
                days = _iter_utc_days(cur_month_start, end_utc)
                with ThreadPoolExecutor(max_workers=self.max_workers) as pool:
                    futs = {pool.submit(self._fetch_day_1m, inst, divisor, d, price_mode, today_utc): d for d in days}
                    parts.extend(
                        _collect_futures_with_progress(
                            futs,
                            self.name,
                            inst,
                            "days",
                            transform=lambda df_d: _resample_ohlcv_df(df_d, "1h"),
                        )
                    )
        else:
            days = _iter_utc_days(start_utc, end_utc)
            with ThreadPoolExecutor(max_workers=self.max_workers) as pool:
                futs = {pool.submit(self._fetch_day_1m, inst, divisor, d, price_mode, today_utc): d for d in days}
                parts.extend(_collect_futures_with_progress(futs, self.name, inst, "days"))

        if not parts:
            raise RuntimeError(
                f"Dukascopy returned zero bars for {inst} ({timeframe}) over {start_utc.date()} -> {end_utc.date()}."
            )

        combined = _normalize_ohlcv_df(pd.concat(parts, ignore_index=True))
        start_s = int(start_utc.timestamp())
        end_s = int(end_utc.timestamp())
        combined = combined[(combined["timestamp"] >= start_s) & (combined["timestamp"] <= end_s)]
        if combined.empty:
            raise RuntimeError(
                f"Dukascopy produced zero bars inside requested range {start_utc} -> {end_utc} for {inst}."
            )
        if step_sec > 60:
            combined = _resample_ohlcv_df(combined, timeframe)
        return _normalize_ohlcv_df(combined)

    def fetch(
        self,
        symbol: str,
        timeframe: str,
        start_dt: dt.datetime,
        end_dt: dt.datetime,
        **kwargs: Any,
    ) -> pd.DataFrame:
        if kwargs.get("from_ticks"):
            raise ValueError(
                "The built-in 'dukascopy' OHLCV adapter does not support --from-ticks. "
                "Install a tick-level historical feed plugin to build bars from raw ticks."
            )
        if kwargs.get("with_orderflow"):
            raise ValueError(
                "The built-in 'dukascopy' OHLCV adapter does not support --with-orderflow. "
                "Install an orderflow plugin to synthesize orderflow metrics."
            )
        return self._fetch_candle_ohlcv(symbol, timeframe, start_dt, end_dt, **kwargs)


class BinanceDeepAdapter(HistoricalFeedAdapter):
    """Multi-year paginated Binance Spot REST klines OHLCV adapter."""

    name = "binance_deep"
    priority = 90
    description = "Paginated Binance REST klines (multi-year crypto OHLCV) — free, no API key."
    supports_ticks = False

    _SUPPORTED_INTERVALS = {
        "1m", "3m", "5m", "15m", "30m", "1h", "2h", "4h", "6h", "8h", "12h", "1d", "1w"
    }

    def __init__(
        self,
        fetcher: Optional[_PoliteHttpFetcher] = None,
    ):
        self._fetcher = fetcher or _PoliteHttpFetcher(min_interval_s=0.1, max_attempts=5)

    def supports(self, symbol: str, timeframe: str = "1m") -> bool:
        resolved = resolve_market_symbol(symbol)
        return resolved.startswith("BINANCE:") or resolved.endswith(("USDT", "USDC", "BUSD"))

    def _fetch_klines_raw(
        self,
        symbol: str,
        timeframe: str,
        start_dt: dt.datetime,
        end_dt: dt.datetime,
    ) -> Tuple[str, str, str, pd.DataFrame]:
        resolved = resolve_market_symbol(symbol)
        pair = resolved.split(":", 1)[1].upper() if ":" in resolved else resolved.upper()
        req_tf = timeframe.lower().strip()
        fetch_tf = req_tf if req_tf in self._SUPPORTED_INTERVALS else "1m"
        step_ms = _timeframe_to_seconds(fetch_tf) * 1000

        start_ms = int(start_dt.astimezone(dt.timezone.utc).timestamp() * 1000)
        end_ms = int(end_dt.astimezone(dt.timezone.utc).timestamp() * 1000)

        rows: List[Dict[str, Any]] = []
        cursor_ms = start_ms
        total_span = max(1, end_ms - start_ms)
        last_emit = 0.0
        pages = 0
        while cursor_ms <= end_ms:
            url = (
                f"https://api.binance.com/api/v3/klines"
                f"?symbol={pair}&interval={fetch_tf}&startTime={cursor_ms}&endTime={end_ms}&limit=1000"
            )
            payload = self._fetcher.fetch_bytes(url)
            if not payload:
                break
            batch = json.loads(payload.decode("utf-8"))
            if not isinstance(batch, list):
                raise RuntimeError(f"Unexpected Binance response for {pair}: {batch}")
            if not batch:
                break

            pages += 1
            for item in batch:
                ts_sec = int(item[0] // 1000)
                o_p = float(item[1])
                h_p = float(item[2])
                l_p = float(item[3])
                c_p = float(item[4])
                vol = float(item[5])
                quote_vol = float(item[7]) if len(item) > 7 else 0.0
                trade_cnt = int(item[8]) if len(item) > 8 else 1
                taker_buy = float(item[9]) if len(item) > 9 else 0.0
                sell_vol = max(0.0, vol - taker_buy)
                delta_v = taker_buy - sell_vol
                tick_vwap = (quote_vol / vol) if vol > 0.0 and quote_vol > 0.0 else ((h_p + l_p + c_p) / 3.0)
                rows.append(
                    {
                        "time": ts_sec,
                        "timestamp": ts_sec,
                        "open": o_p,
                        "high": h_p,
                        "low": l_p,
                        "close": c_p,
                        "volume": vol,
                        "buy_volume": taker_buy,
                        "sell_volume": sell_vol,
                        "delta": delta_v,
                        "delta_pct": (delta_v / vol) if vol > 0.0 else 0.0,
                        "tick_vwap": tick_vwap,
                        "tick_count": trade_cnt,
                        "orderflow_tier": "exchange_aggressor",
                    }
                )

            last_open_ms = int(batch[-1][0])
            now = time.monotonic()
            done_flag = len(batch) < 1000 or last_open_ms >= end_ms
            if done_flag or (now - last_emit) >= 0.35:
                last_emit = now
                pct = 100 if done_flag else min(99, max(1, int(((last_open_ms - start_ms) * 100) / total_span)))
                emit_data_progress(
                    {
                        "stage": "downloading",
                        "source": self.name,
                        "completed": pages,
                        "total": None,
                        "pct": pct,
                        "detail": f"Downloading {pair} ({fetch_tf}) via {self.name} ({len(rows):,} bars)...",
                    }
                )
            if done_flag:
                break
            next_cursor = last_open_ms + step_ms
            if next_cursor <= cursor_ms:
                next_cursor = last_open_ms + 1
            cursor_ms = next_cursor

        if not rows:
            raise RuntimeError(
                f"Binance returned zero klines for {pair} ({fetch_tf}) over {start_dt.date()} -> {end_dt.date()}."
            )

        df_all = (
            pd.DataFrame(rows)
            .drop_duplicates(subset=["timestamp"], keep="last")
            .sort_values("timestamp")
            .reset_index(drop=True)
        )
        return resolved, req_tf, fetch_tf, df_all

    def fetch(
        self,
        symbol: str,
        timeframe: str,
        start_dt: dt.datetime,
        end_dt: dt.datetime,
        **kwargs: Any,
    ) -> pd.DataFrame:
        if kwargs.get("with_orderflow"):
            raise ValueError(
                "The built-in 'binance_deep' OHLCV adapter does not support --with-orderflow. "
                "Install an orderflow plugin to persist taker-buy delta/CVD datasets."
            )
        _resolved, req_tf, fetch_tf, df_all = self._fetch_klines_raw(symbol, timeframe, start_dt, end_dt)
        df_ohlcv = _resample_ohlcv_df(df_all, req_tf) if fetch_tf != req_tf else df_all
        return _normalize_ohlcv_df(df_ohlcv)


class YahooFinanceAdapter(HistoricalFeedAdapter):
    """Yahoo Finance adapter for equities, ETFs, and futures benchmarks (`ES=F`, `NQ=F`, `GC=F`)."""

    name = "yfinance"
    priority = 65
    description = "Yahoo Finance historical OHLCV for equities, ETFs (SPY/QQQ), and futures — free, no API key."
    supports_ticks = False

    _SYMBOL_MAP: Dict[str, str] = {
        "CME_MINI:ES1!": "ES=F",
        "CME_MINI:NQ1!": "NQ=F",
        "COMEX:GC1!": "GC=F",
        "AMEX:SPY": "SPY",
        "NASDAQ:QQQ": "QQQ",
    }

    _TF_MAP: Dict[str, Tuple[str, Optional[int]]] = {
        "1m": ("1m", 7),
        "2m": ("2m", 60),
        "5m": ("5m", 60),
        "15m": ("15m", 60),
        "30m": ("30m", 60),
        "1h": ("1h", 730),
        "60m": ("60m", 730),
        "90m": ("90m", 60),
        "1d": ("1d", None),
        "1w": ("1wk", None),
    }

    @classmethod
    def _resolve_yf_symbol(cls, symbol: str) -> str:
        resolved = resolve_market_symbol(symbol)
        if resolved in cls._SYMBOL_MAP:
            return cls._SYMBOL_MAP[resolved]
        if ":" in resolved:
            _exch, ticker = resolved.split(":", 1)
            return ticker
        return resolved

    def supports(self, symbol: str, timeframe: str = "1m") -> bool:
        resolved = resolve_market_symbol(symbol)
        if resolved in self._SYMBOL_MAP:
            return True
        if resolved.startswith(("AMEX:", "NASDAQ:", "NYSE:", "ARCA:", "BATS:", "^")):
            return True
        return False

    def supports_window(self, symbol: str, timeframe: str = "1m", days: Optional[int] = None) -> bool:
        if not self.supports(symbol, timeframe):
            return False
        if days is not None:
            req_tf = (timeframe or "15m").lower().strip()
            base_tf = req_tf if req_tf in self._TF_MAP else ("1h" if _timeframe_to_seconds(req_tf) >= 3600 else "5m")
            _, max_days = self._TF_MAP[base_tf]
            if max_days is not None and int(days) > max_days:
                return False
        return True

    def fetch(
        self,
        symbol: str,
        timeframe: str,
        start_dt: dt.datetime,
        end_dt: dt.datetime,
        **kwargs: Any,
    ) -> pd.DataFrame:
        req_tf = timeframe.lower().strip()
        base_tf = req_tf if req_tf in self._TF_MAP else ("1h" if _timeframe_to_seconds(req_tf) >= 3600 else "5m")
        yf_interval, max_days = self._TF_MAP[base_tf]
        span_days = max(1, int(np.ceil((end_dt - start_dt).total_seconds() / 86400.0)))
        if max_days is not None and span_days > max_days:
            raise ValueError(
                f"Yahoo Finance caps '{base_tf}' history at {max_days} days (requested {span_days} days). "
                "Reduce --days or choose a higher timeframe (e.g. 1h or 1d)."
            )

        import yfinance as yf

        yf_sym = str(kwargs.get("instrument_id") or self._resolve_yf_symbol(symbol))
        hist = yf.Ticker(yf_sym).history(
            start=start_dt.astimezone(dt.timezone.utc).strftime("%Y-%m-%d"),
            end=(end_dt.astimezone(dt.timezone.utc) + dt.timedelta(days=1)).strftime("%Y-%m-%d"),
            interval=yf_interval,
            auto_adjust=False,
        )
        if hist is None or hist.empty:
            raise RuntimeError(f"Yahoo Finance returned zero bars for '{yf_sym}' ({yf_interval}).")

        idx = pd.DatetimeIndex(hist.index)
        idx = idx.tz_convert("UTC") if idx.tz is not None else idx.tz_localize("UTC")
        ts = idx.as_unit("s").asi8.astype(np.int64)
        df = pd.DataFrame(
            {
                "time": ts,
                "timestamp": ts,
                "open": hist["Open"].to_numpy(dtype=np.float64),
                "high": hist["High"].to_numpy(dtype=np.float64),
                "low": hist["Low"].to_numpy(dtype=np.float64),
                "close": hist["Close"].to_numpy(dtype=np.float64),
                "volume": hist["Volume"].to_numpy(dtype=np.float64),
            }
        )
        start_s = int(start_dt.astimezone(dt.timezone.utc).timestamp())
        end_s = int(end_dt.astimezone(dt.timezone.utc).timestamp())
        df = df[(df["timestamp"] >= start_s) & (df["timestamp"] <= end_s)]
        if base_tf != req_tf:
            df = _resample_ohlcv_df(df, req_tf)
        return _normalize_ohlcv_df(df)


def register_builtin_historical_feeds() -> None:
    """Registers open-source multi-year OHLCV feeds into `core.data.HISTORICAL_FEED_REGISTRY`."""
    for adapter in (
        BinanceDeepAdapter(),
        DukascopyCandleAdapter(),
        YahooFinanceAdapter(),
    ):
        register_historical_feed(adapter.name, adapter)
