import contextlib
import os
import json
import threading
import time
import logging
import urllib.request
from datetime import datetime, timedelta, timezone
from typing import Callable, List, Dict, Any, Optional

import pandas as pd
import numpy as np

logger = logging.getLogger("DataManager")
_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
MARKET_DIR = os.path.join(_ROOT, "data", "market")
CATALOG_PATH = os.path.join(MARKET_DIR, "catalog.json")
TV_MAX_BARS = 5000

_PROGRESS_TLS = threading.local()


@contextlib.contextmanager
def progress_context(callback: Optional[Callable[[Dict[str, Any]], None]]):
    """Thread-local progress callback context for long-running data operations."""
    prev = getattr(_PROGRESS_TLS, "callback", None)
    _PROGRESS_TLS.callback = callback
    try:
        yield
    finally:
        _PROGRESS_TLS.callback = prev


def emit_data_progress(event: Dict[str, Any]) -> None:
    """Safely dispatches a progress event to the active thread-local callback, if any."""
    cb = getattr(_PROGRESS_TLS, "callback", None)
    if cb is None:
        return
    try:
        cb(event)
    except Exception as exc:
        logger.debug(f"[DataManager] Progress callback error: {exc}")

# Institutional TradingView WebSocket Client
try:
    from tradingview_websocket import TradingViewWebSocket
    HAS_TV_WS = True
except ImportError:
    HAS_TV_WS = False
    logger.warning("[DataManager] tradingview_websocket library not installed. Falling back to REST.")


import re as _re

_EXACT_SYMBOL_MAP: Dict[str, str] = {
    # Spot Gold
    "XAUUSD": "OANDA:XAUUSD",
    "GOLD": "OANDA:XAUUSD",
    "XAU": "OANDA:XAUUSD",
    "OANDA": "OANDA:XAUUSD",
    "OANDAXAUUSD": "OANDA:XAUUSD",
    # Gold Futures
    "GC": "COMEX:GC1!",
    "GC1": "COMEX:GC1!",
    "GC1!": "COMEX:GC1!",
    "MGC": "COMEX:GC1!",
    "MGC1": "COMEX:GC1!",
    "MGC1!": "COMEX:GC1!",
    # S&P 500 Futures / Index
    "SP500": "CME_MINI:ES1!",
    "SPX": "CME_MINI:ES1!",
    "ES": "CME_MINI:ES1!",
    "ES1": "CME_MINI:ES1!",
    "ES1!": "CME_MINI:ES1!",
    "MES": "CME_MINI:ES1!",
    "MES1": "CME_MINI:ES1!",
    "MES1!": "CME_MINI:ES1!",
    "US500": "CME_MINI:ES1!",
    "SP500ES": "CME_MINI:ES1!",
    # S&P 500 ETF
    "SPY": "AMEX:SPY",
    # Nasdaq 100 Futures / Index
    "NQ": "CME_MINI:NQ1!",
    "NQ1": "CME_MINI:NQ1!",
    "NQ1!": "CME_MINI:NQ1!",
    "MNQ": "CME_MINI:NQ1!",
    "MNQ1": "CME_MINI:NQ1!",
    "MNQ1!": "CME_MINI:NQ1!",
    "NDX": "CME_MINI:NQ1!",
    "NAS100": "CME_MINI:NQ1!",
    "US100": "CME_MINI:NQ1!",
    "NASDAQ100": "CME_MINI:NQ1!",
    # Nasdaq 100 ETF
    "QQQ": "NASDAQ:QQQ",
    # Crude Oil
    "CL": "TVC:USOIL",
    "CL1": "TVC:USOIL",
    "CL1!": "TVC:USOIL",
    "USOIL": "TVC:USOIL",
    "WTI": "TVC:USOIL",
    "CRUDEOIL": "TVC:USOIL",
    # Major FX
    "EURUSD": "OANDA:EURUSD",
    "OANDAEURUSD": "OANDA:EURUSD",
    "GBPUSD": "OANDA:GBPUSD",
    "OANDAGBPUSD": "OANDA:GBPUSD",
    "USDJPY": "OANDA:USDJPY",
    "OANDAUSDJPY": "OANDA:USDJPY",
    # Major Crypto
    "BTC": "BINANCE:BTCUSDT",
    "BTCUSD": "BINANCE:BTCUSDT",
    "BTCUSDT": "BINANCE:BTCUSDT",
    "BINANCEBTCUSDT": "BINANCE:BTCUSDT",
    "ETH": "BINANCE:ETHUSDT",
    "ETHUSD": "BINANCE:ETHUSDT",
    "ETHUSDT": "BINANCE:ETHUSDT",
    "BINANCEETHUSDT": "BINANCE:ETHUSDT",
    "SOL": "BINANCE:SOLUSDT",
    "SOLUSD": "BINANCE:SOLUSDT",
    "SOLUSDT": "BINANCE:SOLUSDT",
    "BINANCESOLUSDT": "BINANCE:SOLUSDT",
}


def _normalize_ticker_key(raw: str) -> str:
    """Strips parenthetical display suffixes (e.g. 'MNQ (Futures)' -> 'MNQ') and punctuation."""
    s = (raw or "").strip()
    s = _re.sub(r"\([^)]*\)", "", s)
    return s.replace("/", "").replace("-", "").replace(":", "").replace("_", "").replace(" ", "").replace("&", "").upper()


def resolve_market_symbol(symbol: str) -> str:
    """Maps user symbol to institutional exchange symbol using exact normalized lookup (never loose substrings)."""
    raw = (symbol or "").strip()
    if ":" in raw:
        # User explicitly passed exchange:ticker (e.g. COINBASE:BTCUSD, NASDAQ:QQQ, AMEX:SPY, OANDA:XAUUSD)
        return raw.upper()

    upper = _normalize_ticker_key(raw)
    if upper in _EXACT_SYMBOL_MAP:
        return _EXACT_SYMBOL_MAP[upper]
    return upper


def get_market_price_precision(symbol: str) -> int:
    """Returns price decimal precision for asset class (FX: 5 decimals, JPY: 3, Crypto/Indices/Metals: 2)."""
    resolved = resolve_market_symbol(symbol)
    ticker = resolved.split(":", 1)[1] if ":" in resolved else resolved
    if ticker in ("OANDA:XAUUSD", "XAUUSD", "GC1!", "ES1!", "NQ1!", "SPY", "QQQ", "USOIL", "BTCUSDT", "ETHUSDT", "SOLUSDT"):
        return 2
    if len(ticker) == 6 and ticker.isalpha():
        if ticker.endswith("JPY"):
            return 3
        fx_ccys = {"EUR", "GBP", "AUD", "NZD", "CAD", "CHF", "USD", "JPY"}
        if ticker[:3] in fx_ccys and ticker[3:] in fx_ccys:
            return 5
    return 2


def canonical_market_slug(symbol: str) -> str:
    """Returns a clean filesystem slug for a symbol (e.g., XAUUSD, BTCUSDT, SP500, NQ1, QQQ, SPY)."""
    tv_sym = resolve_market_symbol(symbol)
    if tv_sym == "OANDA:XAUUSD":
        return "XAUUSD"
    if tv_sym == "CME_MINI:ES1!":
        return "SP500"
    if tv_sym == "CME_MINI:NQ1!":
        return "NQ1"
    if ":" in tv_sym:
        tv_sym = tv_sym.split(":", 1)[1]
    return "".join(c for c in tv_sym.upper() if c.isalnum()) or "BTCUSDT"


def get_market_dataset_path(symbol: str, timeframe: str = "15m", check_legacy: bool = True) -> str:
    """
    Single Source of Truth resolver for persistent market OHLCV datasets.
    Canonical path: `data/market/<SLUG>_<TF>.csv`
    """
    slug = canonical_market_slug(symbol)
    tf = (timeframe or "15m").lower().strip()
    os.makedirs(MARKET_DIR, exist_ok=True)
    canon_path = os.path.join(MARKET_DIR, f"{slug}_{tf}.csv")
    if os.path.exists(canon_path) or not check_legacy:
        return canon_path

    default_market_dir = os.path.abspath(os.path.join(_ROOT, "data", "market"))
    if os.path.abspath(MARKET_DIR) != default_market_dir:
        return canon_path

    # Check legacy paths in data/ for seamless backward compatibility
    legacy_candidates = []
    if slug == "XAUUSD":
        legacy_candidates.append(os.path.join(_ROOT, "data", f"xauusd_candles_{tf}.csv"))
        if tf == "1m":
            legacy_candidates.append(os.path.join(_ROOT, "data", "xauusd_candles_1m.csv"))
    elif slug == "SP500":
        legacy_candidates.append(os.path.join(_ROOT, "data", f"sp500_candles_{tf}.csv"))
        legacy_candidates.append(os.path.join(_ROOT, "data", "sp500_candles_1m.csv"))
    elif slug == "BTCUSDT":
        if tf == "15m":
            legacy_candidates.append(os.path.join(_ROOT, "data", "candles_15m.csv"))
        legacy_candidates.append(os.path.join(_ROOT, "data", f"btc_candles_{tf}.csv"))

    for cand in legacy_candidates:
        if os.path.exists(cand):
            return cand

    return canon_path


def _market_lock(lock_name: str = ".catalog.lock"):
    """Context manager for advisory file locking on the market cache (prevents concurrent corruption)."""
    import contextlib
    try:
        import fcntl
    except ImportError:
        fcntl = None

    @contextlib.contextmanager
    def _cm():
        os.makedirs(MARKET_DIR, exist_ok=True)
        lock_path = os.path.join(MARKET_DIR, lock_name)
        fh = open(lock_path, "a+", encoding="utf-8")
        try:
            if fcntl is not None:
                fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
            yield
        finally:
            try:
                if fcntl is not None:
                    fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
            finally:
                fh.close()

    return _cm()


def update_market_catalog(symbol: str, timeframe: str, path: str, df: pd.DataFrame, source: str = "live") -> None:
    """Updates `data/market/catalog.json` atomically under a file lock."""
    try:
        with _market_lock(".catalog.lock"):
            catalog: Dict[str, Any] = {}
            if os.path.exists(CATALOG_PATH):
                try:
                    with open(CATALOG_PATH, "r", encoding="utf-8") as f:
                        catalog = json.load(f)
                except Exception:
                    catalog = {}

            slug = canonical_market_slug(symbol)
            tf = (timeframe or "15m").lower().strip()
            key = f"{slug}_{tf}"
            t_col = "timestamp" if "timestamp" in df.columns else ("time" if "time" in df.columns else None)
            start_ts = int(df[t_col].iloc[0]) if (t_col and len(df) > 0) else 0
            end_ts = int(df[t_col].iloc[-1]) if (t_col and len(df) > 0) else 0

            catalog[key] = {
                "symbol": resolve_market_symbol(symbol),
                "slug": slug,
                "timeframe": tf,
                "path": os.path.relpath(path, _ROOT),
                "rows": int(len(df)),
                "start_timestamp": start_ts,
                "end_timestamp": end_ts,
                "source": source,
                "updated_at": datetime.now(timezone.utc).isoformat(),
            }
            tmp_path = f"{CATALOG_PATH}.{os.getpid()}.tmp"
            with open(tmp_path, "w", encoding="utf-8") as f:
                json.dump(catalog, f, indent=2)
            os.replace(tmp_path, CATALOG_PATH)
    except Exception as e:
        logger.debug(f"[DataManager] Catalog update note: {e}")


def get_market_catalog() -> Dict[str, Any]:
    """Returns the persistent market data catalog."""
    if os.path.exists(CATALOG_PATH):
        try:
            with open(CATALOG_PATH, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}
    return {}


def _tf_to_tv_resolution(timeframe: str) -> str:
    """Dynamically converts any timeframe string (1m, 5m, 15m, 30m, 1h, 2h, 4h, 1d, 1w) to TradingView resolution code."""
    if not isinstance(timeframe, str) or not timeframe.strip():
        raise ValueError(f"Unsupported timeframe: {timeframe!r}")
    tf = timeframe.lower().strip()
    if tf in ("d", "1d", "daily", "d1"):
        return "1D"
    if tf in ("w", "1w", "weekly", "w1"):
        return "1W"
    m = _re.fullmatch(r"(\d+)\s*([mhdw])", tf)
    if m:
        val, unit = int(m.group(1)), m.group(2)
        if unit == "m":
            return str(max(1, val))
        if unit == "h":
            return str(max(1, val) * 60)
        if unit == "d":
            return f"{max(1, val)}D"
        if unit == "w":
            return f"{max(1, val)}W"
    # Handle reversed notation like m5, h1, h4, d1
    m_rev = _re.fullmatch(r"([mhdw])(\d+)", tf)
    if m_rev:
        unit, val = m_rev.group(1), int(m_rev.group(2))
        if unit == "m":
            return str(max(1, val))
        if unit == "h":
            return str(max(1, val) * 60)
        if unit == "d":
            return f"{max(1, val)}D"
        if unit == "w":
            return f"{max(1, val)}W"
    if tf.isdigit():
        return tf
    raise ValueError(f"Unsupported timeframe: {timeframe!r}")


def _timeframe_to_seconds(timeframe: str) -> int:
    """Dynamically converts any timeframe string (e.g. 1m, 30m, 2h, 4h, 1d, 1w) into seconds."""
    if not isinstance(timeframe, str) or not timeframe.strip():
        raise ValueError(f"Unsupported timeframe: {timeframe!r}")
    tf = timeframe.lower().strip()
    if tf in ("d", "daily"):
        return 86400
    if tf in ("w", "weekly"):
        return 604800
    m = _re.fullmatch(r"(\d+)\s*([mhdw])", tf)
    if not m:
        m_rev = _re.fullmatch(r"([mhdw])(\d+)", tf)
        if m_rev:
            unit, val = m_rev.group(1), int(m_rev.group(2))
        elif tf.isdigit():
            unit, val = "m", int(tf)
        else:
            raise ValueError(f"Unsupported timeframe: {timeframe!r}")
    else:
        val, unit = int(m.group(1)), m.group(2)

    val = max(1, val)
    if unit == "m":
        return val * 60
    if unit == "h":
        return val * 3600
    if unit == "d":
        return val * 86400
    if unit == "w":
        return val * 604800
    raise ValueError(f"Unsupported timeframe: {timeframe!r}")


def parse_period_to_days(period: Optional[str]) -> Optional[int]:
    """Parses human period strings ('30d', '12w', '6mo', '1y') into calendar days."""
    if not period:
        return None
    p = str(period).strip().lower()
    m = _re.fullmatch(r"(\d+)\s*(d|day|days|w|wk|week|weeks|mo|mon|month|months|y|yr|year|years)", p)
    if not m:
        return None
    val = int(m.group(1))
    unit = m.group(2)
    if unit.startswith("d"):
        return val
    if unit.startswith("w"):
        return val * 7
    if unit.startswith("mo"):
        return val * 30
    if unit.startswith("y"):
        return val * 365
    return None


def bars_for_days(
    timeframe: str,
    days: int,
    buffer: float = 1.15,
    min_bars: int = 500,
    max_bars: int = 250000,
) -> int:
    """
    Single Source of Truth bar-count calculator shared by scan_edge.py, validate_hypothesis.py, and backtest_engine.py.
    Dynamically derives bar depth from `_timeframe_to_seconds` for ANY timeframe (30m, 2h, 4h, 1d, etc.).
    """
    tf_sec = max(60, _timeframe_to_seconds(timeframe))
    days_req = max(1, int(days or 30))
    bars_per_day = 86400.0 / float(tf_sec)
    raw_bars = int(days_req * bars_per_day * float(buffer))
    return max(int(min_bars), min(int(max_bars), raw_bars))


def resample_candles(candles: List[Dict[str, Any]], target_timeframe: str) -> List[Dict[str, Any]]:
    """
    Vectorized, deterministic candlestick resampling from base bars (e.g. 1m)
    to any higher timeframe (3m, 5m, 15m, 1h, 2h, 4h, 1d).
    Strictly aligns candle time boundaries to epoch modulo: (t // step_sec) * step_sec.
    Preserves full float price precision (never truncates FX or low-priced assets to 2 decimals).
    """
    if not candles:
        return []

    step_sec = _timeframe_to_seconds(target_timeframe)
    if step_sec <= 60:
        return candles

    buckets: Dict[int, Dict[str, Any]] = {}
    for c in candles:
        raw_t = int(c.get("timestamp") or c.get("time") or 0)
        if raw_t <= 0:
            continue
        bucket_t = (raw_t // step_sec) * step_sec
        o = float(c["open"])
        h = float(c["high"])
        l = float(c["low"])
        cl = float(c["close"])
        v = float(c.get("volume", 0.0))

        if bucket_t not in buckets:
            buckets[bucket_t] = {
                "time": bucket_t,
                "timestamp": bucket_t,
                "open": o,
                "high": h,
                "low": l,
                "close": cl,
                "volume": v
            }
        else:
            b = buckets[bucket_t]
            b["high"] = max(b["high"], h)
            b["low"] = min(b["low"], l)
            b["close"] = cl
            b["volume"] = b["volume"] + v

    return list(buckets.values())


def fetch_candles_via_tv(symbol: str, timeframe: str = "1m", count: int = 2000) -> List[Dict[str, Any]]:
    """
    Pulls authentic institutional historical bars using TradingViewWebSocket for ANY symbol/timeframe.
    """
    if not HAS_TV_WS:
        return []

    tv_sym = resolve_market_symbol(symbol)
    tv_tf = _tf_to_tv_resolution(timeframe)
    logger.info(f"[DataManager] Fetching {count} bars for {tv_sym} ({timeframe} -> {tv_tf}) via TradingView WebSocket...")

    try:
        ws = TradingViewWebSocket(tv_sym, tv_tf, count)
        ws.connect()
        ws.run()
        raw_bars = ws.result_data
        if not raw_bars:
            logger.warning(f"[DataManager] No bars returned from TradingView WS for {tv_sym}")
            return []

        candles = []
        for b in raw_bars:
            v = b.get("v", [])
            if len(v) >= 5:
                candles.append({
                    "time": int(v[0]),
                    "timestamp": int(v[0]),
                    "open": float(v[1]),
                    "high": float(v[2]),
                    "low": float(v[3]),
                    "close": float(v[4]),
                    "volume": float(v[5] or 0.0) if len(v) > 5 else 0.0
                })

        logger.info(f"[DataManager] Successfully received {len(candles)} authentic bars for {tv_sym}")
        return candles
    except Exception as e:
        logger.warning(f"[DataManager] TradingView WS fetch error for {tv_sym}: {e}")
        return []


CANONICAL_OHLCV_COLUMNS = ["time", "timestamp", "open", "high", "low", "close", "volume"]


def _normalize_ohlcv_df(df: pd.DataFrame) -> pd.DataFrame:
    """Normalizes an OHLCV DataFrame to the canonical schema sorted ascending by epoch seconds."""
    if df is None or df.empty:
        return pd.DataFrame(columns=CANONICAL_OHLCV_COLUMNS)

    out = df.copy()
    if "timestamp" not in out.columns:
        if "time" in out.columns:
            out["timestamp"] = out["time"]
        elif isinstance(out.index, pd.DatetimeIndex):
            idx = out.index.tz_convert("UTC") if out.index.tz is not None else out.index.tz_localize("UTC")
            out["timestamp"] = idx.as_unit("s").asi8
        else:
            raise ValueError("OHLCV DataFrame missing 'timestamp' or 'time' column.")

    if "time" not in out.columns:
        out["time"] = out["timestamp"]

    if "volume" not in out.columns:
        out["volume"] = 0.0

    out = out.dropna(subset=["timestamp", "open", "high", "low", "close"]).copy()
    if out.empty:
        return pd.DataFrame(columns=CANONICAL_OHLCV_COLUMNS)

    out["timestamp"] = pd.to_numeric(out["timestamp"], errors="coerce")
    out = out.dropna(subset=["timestamp"]).copy()
    out["timestamp"] = out["timestamp"].astype(np.int64)
    out["time"] = out["timestamp"]
    for col in ("open", "high", "low", "close", "volume"):
        out[col] = pd.to_numeric(out[col], errors="coerce").fillna(0.0 if col == "volume" else np.nan)
    out = out.dropna(subset=["open", "high", "low", "close"]).copy()
    out = out[out["timestamp"] > 0]
    out = out.drop_duplicates(subset=["timestamp"], keep="last").sort_values("timestamp")
    return out[CANONICAL_OHLCV_COLUMNS].reset_index(drop=True)


def _save_canonical_and_legacy(
    symbol: str,
    timeframe: str,
    df: pd.DataFrame,
    legacy_path: Optional[str] = None,
    source: str = "live",
    replace_existing: bool = False,
) -> None:
    """Persists OHLCV DataFrame atomically under a per-dataset file lock and updates catalog."""
    slug = canonical_market_slug(symbol)
    tf = (timeframe or "15m").lower().strip()
    canon_path = get_market_dataset_path(symbol, timeframe, check_legacy=False)
    os.makedirs(os.path.dirname(canon_path), exist_ok=True)
    df = _normalize_ohlcv_df(df)
    if df.empty:
        return

    with _market_lock(f".{slug}_{tf}.lock"):
        # Protect deep historical datasets from being truncated by short live slices unless
        # explicitly replacing basis-mismatched data.
        if not replace_existing and os.path.exists(canon_path):
            try:
                df_existing = pd.read_csv(canon_path)
                if not df_existing.empty:
                    df_existing = _normalize_ohlcv_df(df_existing)
                    if not df_existing.empty:
                        df = _normalize_ohlcv_df(pd.concat([df_existing, df], ignore_index=True))
            except Exception:
                pass

        tmp_canon = f"{canon_path}.{os.getpid()}.tmp"
        df.to_csv(tmp_canon, index=False)
        os.replace(tmp_canon, canon_path)

        if legacy_path and os.path.abspath(legacy_path) != os.path.abspath(canon_path):
            try:
                os.makedirs(os.path.dirname(legacy_path), exist_ok=True)
                df_leg = df
                if not replace_existing and os.path.exists(legacy_path):
                    try:
                        df_leg_existing = pd.read_csv(legacy_path)
                        if not df_leg_existing.empty:
                            df_leg = _normalize_ohlcv_df(pd.concat([_normalize_ohlcv_df(df_leg_existing), df], ignore_index=True))
                    except Exception:
                        pass
                tmp_leg = f"{legacy_path}.{os.getpid()}.tmp"
                df_leg.to_csv(tmp_leg, index=False)
                os.replace(tmp_leg, legacy_path)
            except Exception:
                pass

    update_market_catalog(symbol, timeframe, canon_path, df, source=source)


def _fetch_binance_rest_klines(clean_sym: str, interval: str, count: int = 1000) -> List[Dict[str, Any]]:
    """Direct Binance REST API fallback for BINANCE:* / *USDT symbols (full float precision)."""
    pair = clean_sym.split(":", 1)[1].upper() if ":" in clean_sym else clean_sym.upper()
    url = (
        f"https://api.binance.com/api/v3/klines"
        f"?symbol={pair}&interval={interval}&limit={min(1000, max(1, int(count)))}"
    )
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=10) as resp:
            raw = json.loads(resp.read().decode("utf-8"))
            return [
                {
                    "time": int(item[0] // 1000),
                    "timestamp": int(item[0] // 1000),
                    "open": float(item[1]),
                    "high": float(item[2]),
                    "low": float(item[3]),
                    "close": float(item[4]),
                    "volume": float(item[5]),
                }
                for item in raw
            ]
    except Exception as e:
        logger.warning(f"[DataManager] Binance REST fallback error for {pair}: {e}")
        return []


def sync_30d_candles(symbol: str = "BTC/USDT", output_path: str = "", timeframe: str = "15m") -> str:
    """Synchronizes real market data (10,000+ candles) and updates canonical + output_path CSV."""
    if not output_path:
        output_path = get_market_dataset_path(symbol, timeframe, check_legacy=False)
    candles = fetch_ohlcv(symbol, timeframe=timeframe, count=10000, use_cache=False)
    if candles:
        df = pd.DataFrame(candles)
        if "time" in df.columns and "timestamp" not in df.columns:
            df.rename(columns={"time": "timestamp"}, inplace=True)
        _save_canonical_and_legacy(symbol, timeframe, df, output_path, source="sync_30d")
        logger.info(f"[DataManager] Synchronized {output_path} with {len(df)} authentic candles")
    return output_path


def _read_cached_ohlcv(csv_path: str, eff_count: int, as_dataframe: bool) -> Any:
    """Loads cached OHLCV CSV, trims to `eff_count` bars, and formats as UTC-indexed DataFrame or records."""
    df_disk = pd.read_csv(csv_path)
    df_disk = _normalize_ohlcv_df(df_disk)
    if df_disk.empty:
        return pd.DataFrame() if as_dataframe else []
    df_disk = df_disk.tail(eff_count).copy()
    if as_dataframe:
        df_disk.index = pd.to_datetime(df_disk["timestamp"], unit="s", utc=True)
        df_disk.index.name = "dt"
        return df_disk
    return df_disk.to_dict(orient="records")


def fetch_ohlcv(symbol: str, timeframe: str = "15m", count: int = 1500, period: Optional[str] = None, use_cache: bool = True):
    """Unified SSOT candle fetcher with dynamic period, timeframe, plugin historical routing, and deep disk-cache support."""
    tf_sec = _timeframe_to_seconds(timeframe)
    resolved = resolve_market_symbol(symbol)
    eff_count = int(count) if count else 1500
    period_days = parse_period_to_days(period)
    if period_days is not None:
        period_bars = bars_for_days(timeframe, period_days)
        eff_count = max(eff_count, period_bars)
    req_days = period_days if period_days is not None else max(1, int(np.ceil((eff_count * tf_sec) / 86400.0)))

    csv_path = get_market_dataset_path(resolved, timeframe, check_legacy=True)
    cache_covers_window = False
    if use_cache and os.path.exists(csv_path):
        try:
            df_cached = _read_cached_ohlcv(csv_path, eff_count, as_dataframe=True)
            if not df_cached.empty:
                first_ts = int(df_cached["timestamp"].iloc[0])
                last_ts = int(df_cached["timestamp"].iloc[-1])
                span_days = (last_ts - first_ts) / 86400.0
                cache_covers_window = (len(df_cached) >= eff_count) or (
                    period_days is not None and span_days >= max(1.0, float(period_days) - 1.5)
                )
                if cache_covers_window and (time.time() - last_ts) < tf_sec:
                    return df_cached
        except Exception as e_pre:
            logger.debug(f"[DataManager] Cache pre-check note for '{csv_path}': {e_pre}")

    # Automatic plugin historical-feed backfill when cache does not cover requested window:
    if use_cache and not cache_covers_window:
        try:
            adapter = resolve_historical_feed(resolved, timeframe, source="auto", days=req_days)
        except ValueError:
            adapter = None
        if adapter is not None and adapter.name != "tradingview":
            try:
                sync_historical_data(
                    symbol=resolved,
                    timeframe=timeframe,
                    days=req_days,
                    source=adapter.name,
                    resample_all=False,
                    stitch_live_tail=adapter.allows_live_tail_stitch(resolved),
                    incremental=True,
                )
                if os.path.exists(csv_path):
                    df_synced = _read_cached_ohlcv(csv_path, eff_count, as_dataframe=True)
                    if not df_synced.empty:
                        return df_synced
            except Exception as e_hist:
                logger.warning(
                    f"[DataManager] Historical feed '{adapter.name}' backfill note for '{resolved}' ({timeframe}, {req_days}d): {e_hist}"
                )

    tv_count = min(eff_count, TV_MAX_BARS)
    candles = fetch_candles_via_tv(resolved, timeframe, count=tv_count)
    if not candles and (resolved.startswith("BINANCE:") or resolved.endswith(("USDT", "USDC", "BUSD"))):
        candles = _fetch_binance_rest_klines(resolved, timeframe, tv_count)

    if candles:
        try:
            df_fresh = pd.DataFrame(candles)
            if not df_fresh.empty:
                if "time" in df_fresh.columns and "timestamp" not in df_fresh.columns:
                    df_fresh.rename(columns={"time": "timestamp"}, inplace=True)
                _save_canonical_and_legacy(resolved, timeframe, df_fresh, source="live_fetch")
        except Exception as e_save:
            logger.warning(f"[DataManager] Failed persisting live candles for '{resolved}' ({timeframe}): {e_save}")

    # When use_cache=True, prefer the merged canonical disk cache so deep history is preserved
    # rather than truncated to TradingView's live window.
    if use_cache and os.path.exists(csv_path):
        try:
            df_merged = _read_cached_ohlcv(csv_path, eff_count, as_dataframe=True)
            if not df_merged.empty:
                return df_merged
        except Exception as e_disk:
            logger.warning(f"[DataManager] Error reading local cache '{csv_path}': {e_disk}")

    if not candles and os.path.exists(csv_path):
        try:
            cached = _read_cached_ohlcv(csv_path, eff_count, as_dataframe=use_cache)
            if len(cached) > 0:
                return cached
        except Exception as e_disk:
            logger.warning(f"[DataManager] Error reading local cache '{csv_path}': {e_disk}")

    if not candles and not HAS_TV_WS:
        logger.error(
            f"[DataManager] Cannot fetch '{resolved}' ({timeframe}): `tradingview_websocket` is not installed "
            "and no local cache exists. Install `tradingview_websocket` (`pip install -r requirements.txt`)."
        )

    if candles and use_cache:
        try:
            df = _normalize_ohlcv_df(pd.DataFrame(candles))
            if not df.empty:
                df.index = pd.to_datetime(df["timestamp"], unit="s", utc=True)
                df.index.name = "dt"
                return df
        except Exception as e_df:
            logger.warning(f"[DataManager] Failed building OHLCV DataFrame for '{resolved}': {e_df}")
    return candles


# ─────────────────────────────────────────────────────────────────────────────
# Universal Historical Feed Registry & Backfill Engine (Plugin-Extensible)
# ─────────────────────────────────────────────────────────────────────────────

class HistoricalFeedAdapter:
    """
    Base interface for historical market data feed adapters.
    Plugins register additional multi-year / tick-level adapters into
    HISTORICAL_FEED_REGISTRY without coupling open-source core to any vendor.
    """

    name: str = "base"
    priority: int = 50
    description: str = ""
    supports_ticks: bool = False

    def supports(self, symbol: str, timeframe: str = "1m") -> bool:
        return False

    def supports_window(self, symbol: str, timeframe: str = "1m", days: Optional[int] = None) -> bool:
        return self.supports(symbol, timeframe)

    def priority_for(self, symbol: str, timeframe: str = "1m", days: Optional[int] = None) -> int:
        return int(getattr(self, "priority", 0))

    def allows_live_tail_stitch(self, symbol: str) -> bool:
        return True

    def fetch(
        self,
        symbol: str,
        timeframe: str,
        start_dt: datetime,
        end_dt: datetime,
        **kwargs: Any,
    ) -> pd.DataFrame:
        raise NotImplementedError

    def on_sync_complete(
        self,
        symbol: str,
        base_timeframe: str,
        target_timeframes: List[str],
        df_base: pd.DataFrame,
        **adapter_kwargs: Any,
    ) -> Optional[Dict[str, Any]]:
        """Optional post-sync hook for plugin adapters to persist or resample derived datasets."""
        return None


class MarketDataEnricher:
    """
    Base interface for pluggable market DataFrame enrichers
    registered into DATA_ENRICHER_REGISTRY.
    """

    name: str = "base"
    priority: int = 50
    description: str = ""

    def supports(self, symbol: str, timeframe: str = "15m") -> bool:
        return False

    def enrich(
        self,
        df: pd.DataFrame,
        symbol: str,
        timeframe: str,
        *,
        required: bool = False,
        auto_sync: bool = False,
        min_tier: Optional[str] = None,
        days: Optional[int] = None,
    ) -> pd.DataFrame:
        return df


DATA_ENRICHER_REGISTRY: Dict[str, MarketDataEnricher] = {}


def register_data_enricher(name: str, enricher: MarketDataEnricher) -> None:
    """Registers a market DataFrame enricher by lowercase name."""
    key = (name or getattr(enricher, "name", "")).strip().lower()
    if not key:
        raise ValueError("Data enricher name cannot be empty.")
    DATA_ENRICHER_REGISTRY[key] = enricher


def list_data_enrichers(load_plugins: bool = True) -> List[Dict[str, Any]]:
    """Lists all registered market DataFrame enrichers sorted by descending priority."""
    if load_plugins:
        _ensure_plugin_feeds_loaded()
    items = [
        {
            "name": name,
            "priority": int(getattr(enricher, "priority", 0)),
            "description": str(getattr(enricher, "description", "")),
        }
        for name, enricher in DATA_ENRICHER_REGISTRY.items()
    ]
    items.sort(key=lambda item: (-item["priority"], item["name"]))
    return items


def enrich_market_dataframe(
    df: pd.DataFrame,
    symbol: str,
    timeframe: str = "15m",
    *,
    required: bool = False,
    auto_sync: bool = False,
    min_tier: Optional[str] = None,
    days: Optional[int] = None,
    load_plugins: bool = True,
) -> pd.DataFrame:
    """
    Runs all matching registered MarketDataEnricher plugins on `df` in descending
    priority order while preserving `df.index` and core OHLCV columns intact.
    When `required=True` and no enricher handles `(symbol, timeframe)`, fails loudly.
    """
    if df is None or df.empty:
        if required:
            raise RuntimeError(
                f"Cannot enrich empty DataFrame for '{symbol}' ({timeframe})."
            )
        return df

    if load_plugins:
        _ensure_plugin_feeds_loaded()

    resolved = resolve_market_symbol(symbol)
    candidates = [
        enricher
        for enricher in DATA_ENRICHER_REGISTRY.values()
        if enricher.supports(resolved, timeframe)
    ]
    candidates.sort(key=lambda e: (-int(getattr(e, "priority", 0)), str(getattr(e, "name", ""))))

    if not candidates:
        if required:
            raise RuntimeError(
                f"Strategy requires enriched market data for '{resolved}' ({timeframe}), "
                "but no registered MarketDataEnricher supports it. Ensure the required plugin is installed."
            )
        return df

    orig_index = df.index
    out = df
    applied = 0
    for enricher in candidates:
        res = enricher.enrich(
            out,
            resolved,
            timeframe,
            required=required,
            auto_sync=auto_sync,
            min_tier=min_tier,
            days=days,
        )
        if isinstance(res, pd.DataFrame):
            out = res
            applied += 1

    if required and applied == 0:
        raise RuntimeError(
            f"Market data enrichment was required for '{resolved}' ({timeframe}) but no enricher produced output."
        )
    if len(out) == len(orig_index) and not out.index.equals(orig_index):
        out = out.copy()
        out.index = orig_index
    return out


HISTORICAL_FEED_REGISTRY: Dict[str, HistoricalFeedAdapter] = {}
_PLUGIN_FEEDS_LOADED: bool = False


def _ensure_plugin_feeds_loaded() -> None:
    global _PLUGIN_FEEDS_LOADED
    if _PLUGIN_FEEDS_LOADED:
        return
    _PLUGIN_FEEDS_LOADED = True
    try:
        from server.plugin_loader import plugin_manager
        plugin_manager.load_plugin_modules()
    except Exception as exc:
        logger.debug(f"[DataManager] Plugin feed discovery skipped: {exc}")


def register_historical_feed(name: str, adapter: HistoricalFeedAdapter) -> None:
    """Registers a historical data feed adapter by lowercase source name."""
    key = (name or getattr(adapter, "name", "")).strip().lower()
    if not key:
        raise ValueError("Historical feed name cannot be empty.")
    HISTORICAL_FEED_REGISTRY[key] = adapter


def get_historical_feed(name: str, load_plugins: bool = True) -> Optional[HistoricalFeedAdapter]:
    if load_plugins:
        _ensure_plugin_feeds_loaded()
    return HISTORICAL_FEED_REGISTRY.get((name or "").strip().lower())


def list_historical_feeds(load_plugins: bool = True) -> List[Dict[str, Any]]:
    """Lists all registered historical feeds sorted by descending priority."""
    if load_plugins:
        _ensure_plugin_feeds_loaded()
    items = [
        {
            "name": name,
            "priority": int(getattr(adapter, "priority", 0)),
            "description": str(getattr(adapter, "description", "")),
            "supports_ticks": bool(getattr(adapter, "supports_ticks", False)),
        }
        for name, adapter in HISTORICAL_FEED_REGISTRY.items()
    ]
    items.sort(key=lambda item: (-item["priority"], item["name"]))
    return items


def resolve_historical_feed(
    symbol: str,
    timeframe: str = "15m",
    source: str = "auto",
    load_plugins: bool = True,
    days: Optional[int] = None,
) -> HistoricalFeedAdapter:
    """Resolves either an explicit historical feed source or the highest-priority matching adapter."""
    if load_plugins:
        _ensure_plugin_feeds_loaded()

    resolved = resolve_market_symbol(symbol)
    src = (source or "auto").strip().lower()
    if src != "auto":
        adapter = HISTORICAL_FEED_REGISTRY.get(src)
        if adapter is None:
            available = ", ".join(sorted(HISTORICAL_FEED_REGISTRY.keys())) or "none"
            raise ValueError(f"Unknown historical feed '{source}'. Available sources: {available}")
        return adapter

    candidates = [
        adapter
        for adapter in HISTORICAL_FEED_REGISTRY.values()
        if adapter.supports_window(resolved, timeframe, days)
    ]
    if not candidates:
        raise ValueError(f"No registered historical feed supports '{resolved}' ({timeframe}).")
    candidates.sort(key=lambda a: (-int(a.priority_for(resolved, timeframe, days)), str(getattr(a, "name", ""))))
    return candidates[0]


class TradingViewHistoricalFeed(HistoricalFeedAdapter):
    """Default open-source historical feed backed by TradingView WebSocket."""

    name = "tradingview"
    priority = 10
    description = "Default TradingView WebSocket feed (recent window up to ~5,000 bars)."
    supports_ticks = False

    def supports(self, symbol: str, timeframe: str = "1m") -> bool:
        return True

    def fetch(
        self,
        symbol: str,
        timeframe: str,
        start_dt: datetime,
        end_dt: datetime,
        **kwargs: Any,
    ) -> pd.DataFrame:
        resolved = resolve_market_symbol(symbol)
        days = max(1, int(np.ceil((end_dt - start_dt).total_seconds() / 86400.0)))
        count = min(bars_for_days(timeframe, days), TV_MAX_BARS)
        candles = fetch_candles_via_tv(resolved, timeframe, count=count)
        if not candles and (resolved.startswith("BINANCE:") or resolved.endswith(("USDT", "USDC", "BUSD"))):
            candles = _fetch_binance_rest_klines(resolved, timeframe, count)
        if not candles:
            raise RuntimeError(
                f"TradingView feed returned no bars for '{resolved}' ({timeframe})."
            )
        return _normalize_ohlcv_df(pd.DataFrame(candles))


register_historical_feed("tradingview", TradingViewHistoricalFeed())


def _resample_ohlcv_df(df_base: pd.DataFrame, target_timeframe: str) -> pd.DataFrame:
    """Vectorized epoch-modulo OHLCV resampling preserving full float precision."""
    df = _normalize_ohlcv_df(df_base)
    if df.empty:
        return df

    step_sec = _timeframe_to_seconds(target_timeframe)
    if step_sec <= 60:
        return df

    buckets = (df["timestamp"].to_numpy(dtype=np.int64) // step_sec) * step_sec
    work = df.assign(_bucket=buckets)
    grouped = work.groupby("_bucket", sort=True)
    res = pd.DataFrame(
        {
            "open": grouped["open"].first(),
            "high": grouped["high"].max(),
            "low": grouped["low"].min(),
            "close": grouped["close"].last(),
            "volume": grouped["volume"].sum(),
        }
    )
    res.insert(0, "timestamp", res.index.astype(np.int64))
    res.insert(0, "time", res["timestamp"])
    return res.reset_index(drop=True)


def sync_historical_data(
    symbol: str,
    timeframe: str = "15m",
    days: int = 365,
    source: str = "auto",
    resample_all: bool = False,
    stitch_live_tail: bool = True,
    incremental: bool = True,
    target_tfs: Optional[List[str]] = None,
    **adapter_kwargs: Any,
) -> Dict[str, Any]:
    """
    SSOT historical backfill & cache synchronization across any registered feed adapter.
    Persists canonical OHLCV CSVs in `data/market/` and updates `catalog.json`.
    """
    resolved = resolve_market_symbol(symbol)
    slug = canonical_market_slug(resolved)
    req_tf = (timeframe or "15m").lower().strip()
    _timeframe_to_seconds(req_tf)

    base_tf = "1m" if resample_all else req_tf
    tfs_to_write = (
        [t.lower().strip() for t in target_tfs]
        if target_tfs
        else (["1m", "5m", "15m", "30m", "1h", "4h", "1d"] if resample_all else [base_tf])
    )
    for tf_item in tfs_to_write:
        _timeframe_to_seconds(tf_item)

    adapter = resolve_historical_feed(resolved, base_tf, source=source, days=days)
    effective_stitch = bool(
        stitch_live_tail
        and adapter.name != "tradingview"
        and adapter.allows_live_tail_stitch(resolved)
    )
    source_tag = f"historical:{adapter.name}"

    replace_existing = False
    if not adapter.allows_live_tail_stitch(resolved):
        existing_meta = get_market_catalog().get(f"{slug}_{base_tf}", {})
        existing_src = str(existing_meta.get("source") or "")
        if existing_src and existing_src != source_tag:
            incremental = False
            replace_existing = True

    end_dt = datetime.now(timezone.utc)
    start_dt = end_dt - timedelta(days=max(1, int(days)))
    fetch_start_dt = start_dt

    base_csv = get_market_dataset_path(resolved, base_tf, check_legacy=False)
    if incremental and os.path.exists(base_csv):
        try:
            df_existing = _normalize_ohlcv_df(pd.read_csv(base_csv))
            if not df_existing.empty:
                first_existing = datetime.fromtimestamp(int(df_existing["timestamp"].iloc[0]), tz=timezone.utc)
                last_existing = datetime.fromtimestamp(int(df_existing["timestamp"].iloc[-1]), tz=timezone.utc)
                if first_existing <= (start_dt + timedelta(days=2)):
                    candidate_start = last_existing - timedelta(days=2)
                    if candidate_start > start_dt and candidate_start < end_dt:
                        fetch_start_dt = candidate_start
        except Exception as exc:
            logger.debug(f"[DataManager] Incremental window check skipped for {base_csv}: {exc}")

    emit_data_progress({
        "stage": "backfill_start",
        "source": adapter.name,
        "symbol": resolved,
        "timeframe": base_tf,
        "pct": 0,
        "detail": f"Syncing {resolved} ({base_tf}) via {adapter.name}...",
    })

    df_fetched = adapter.fetch(resolved, base_tf, fetch_start_dt, end_dt, **adapter_kwargs)
    df_norm = _normalize_ohlcv_df(df_fetched)
    if df_norm.empty:
        raise RuntimeError(
            f"Historical feed '{adapter.name}' returned empty data for '{resolved}' ({base_tf}) "
            f"across {fetch_start_dt.date()} -> {end_dt.date()}."
        )

    emit_data_progress({
        "stage": "saving",
        "source": adapter.name,
        "symbol": resolved,
        "timeframe": base_tf,
        "pct": 95,
        "detail": f"Saving {resolved} ({base_tf}) cache ({len(df_norm):,} bars)...",
    })

    _save_canonical_and_legacy(
        resolved,
        base_tf,
        df_norm,
        source=source_tag,
        replace_existing=replace_existing,
    )

    df_full_base = _normalize_ohlcv_df(pd.read_csv(base_csv))
    written_tfs: Dict[str, Dict[str, Any]] = {}

    for tf_item in tfs_to_write:
        if tf_item == base_tf:
            df_tf = df_full_base
        else:
            df_tf = _resample_ohlcv_df(df_full_base, tf_item)
            if not df_tf.empty:
                _save_canonical_and_legacy(
                    resolved,
                    tf_item,
                    df_tf,
                    source=source_tag,
                    replace_existing=replace_existing,
                )

        if effective_stitch:
            try:
                live_tail = fetch_candles_via_tv(resolved, tf_item, count=500)
                if live_tail:
                    _save_canonical_and_legacy(resolved, tf_item, pd.DataFrame(live_tail), source=source_tag)
            except Exception as exc_tail:
                logger.warning(f"[DataManager] Live tail stitch skipped for {resolved} ({tf_item}): {exc_tail}")

        tf_path = get_market_dataset_path(resolved, tf_item, check_legacy=False)
        if os.path.exists(tf_path):
            df_final = _normalize_ohlcv_df(pd.read_csv(tf_path))
            if not df_final.empty:
                start_ts = int(df_final["timestamp"].iloc[0])
                end_ts = int(df_final["timestamp"].iloc[-1])
                written_tfs[tf_item] = {
                    "path": tf_path,
                    "rows": int(len(df_final)),
                    "start_timestamp": start_ts,
                    "end_timestamp": end_ts,
                    "start_utc": datetime.fromtimestamp(start_ts, tz=timezone.utc).isoformat(),
                    "end_utc": datetime.fromtimestamp(end_ts, tz=timezone.utc).isoformat(),
                }

    ext_meta = adapter.on_sync_complete(
        resolved,
        base_tf,
        tfs_to_write,
        df_full_base,
        **adapter_kwargs,
    )

    report: Dict[str, Any] = {
        "symbol": resolved,
        "slug": slug,
        "source": adapter.name,
        "fetch_start_utc": fetch_start_dt.isoformat(),
        "fetch_end_utc": end_dt.isoformat(),
        "timeframes": written_tfs,
    }
    if ext_meta is not None:
        report["extensions"] = ext_meta
    return report


# Register built-in open-source multi-year OHLCV feeds (dukascopy, binance_deep, yfinance)
from .historical_feeds import register_builtin_historical_feeds as _register_builtin_historical_feeds  # noqa: E402

_register_builtin_historical_feeds()
