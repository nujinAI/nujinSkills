#!/usr/bin/env python3
"""
tools/sync_market_data.py — Universal Historical Market Data Backfill & Cache CLI.

Queries installed historical feed adapters via core.data.HISTORICAL_FEED_REGISTRY,
persists canonical OHLCV CSVs in data/market/, updates catalog.json, and optionally
stitches the live TradingView tail up to the current bar.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from typing import Any, Dict

CURRENT_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = os.path.abspath(os.path.join(CURRENT_DIR, ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from core.data import (  # noqa: E402
    get_market_catalog,
    list_historical_feeds,
    sync_historical_data,
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Sync multi-year historical market data into NujinSkills' canonical OHLCV cache."
    )
    parser.add_argument("--list-sources", action="store_true", help="List all available historical feed sources.")
    parser.add_argument("--status", action="store_true", help="Show current cached datasets from data/market/catalog.json.")
    parser.add_argument("--symbol", type=str, default="OANDA:XAUUSD", help="Market symbol (e.g. OANDA:XAUUSD, BINANCE:BTCUSDT).")
    parser.add_argument("--tf", type=str, default="15m", help="Target timeframe (e.g. 1m, 5m, 15m, 30m, 1h, 4h, 1d).")
    parser.add_argument("--days", type=int, default=365, help="Lookback calendar days to sync (default: 365).")
    parser.add_argument("--source", type=str, default="auto", help="Historical feed source name or 'auto' (default: auto).")
    parser.add_argument("--resample-all", action="store_true", help="Fetch 1m base history and resample 1m,5m,15m,30m,1h,4h,1d.")
    parser.add_argument("--no-stitch", action="store_true", help="Skip stitching the recent live TradingView tail.")
    parser.add_argument("--full-refresh", action="store_true", help="Re-fetch full lookback instead of incremental tail refresh.")
    parser.add_argument("--from-ticks", action="store_true", help="Adapter option: derive bars from raw ticks when supported.")
    parser.add_argument("--with-orderflow", action="store_true", help="Adapter option: persist extended orderflow metrics when supported.")
    parser.add_argument("--instrument-id", type=str, default=None, help="Adapter option: explicit upstream instrument identifier.")
    parser.add_argument("--point-divisor", type=float, default=None, help="Adapter option: explicit integer-to-price point divisor.")
    parser.add_argument("--price-mode", choices=["mid", "bid", "ask"], default="mid", help="Adapter option: price series mode (default: mid).")
    parser.add_argument("--local-tick-dir", type=str, default=None, help="Adapter option: directory of local tick archives to ingest.")
    parser.add_argument("--json", action="store_true", help="Emit JSON output.")
    return parser.parse_args()


def _print_sources(as_json: bool) -> int:
    feeds = list_historical_feeds(load_plugins=True)
    if as_json:
        print(json.dumps({"sources": feeds}, indent=2))
        return 0
    print("\nAvailable Historical Data Sources:")
    print("-" * 78)
    for item in feeds:
        tick_flag = "ticks+ohlcv" if item["supports_ticks"] else "ohlcv"
        print(f"  {item['name']:<18} [prio={item['priority']:<3} | {tick_flag:<11}] {item['description']}")
    print("-" * 78 + "\n")
    return 0


def _print_status(as_json: bool) -> int:
    catalog = get_market_catalog()
    if as_json:
        print(json.dumps({"datasets": catalog}, indent=2))
        return 0
    if not catalog:
        print("No cached market datasets found in data/market/catalog.json.")
        return 0
    print("\nCached Market Datasets:")
    print("-" * 96)
    for key in sorted(catalog.keys()):
        entry = catalog[key]
        s_ts = int(entry.get("start_timestamp") or 0)
        e_ts = int(entry.get("end_timestamp") or 0)
        s_str = datetime.fromtimestamp(s_ts, tz=timezone.utc).strftime("%Y-%m-%d %H:%M") if s_ts else "n/a"
        e_str = datetime.fromtimestamp(e_ts, tz=timezone.utc).strftime("%Y-%m-%d %H:%M") if e_ts else "n/a"
        print(
            f"  {key:<16} | {entry.get('rows', 0):>8,} bars | {s_str} -> {e_str} UTC | src={entry.get('source', 'unknown')}"
        )
    print("-" * 96 + "\n")
    return 0


def main() -> int:
    args = parse_args()
    if args.list_sources:
        return _print_sources(args.json)
    if args.status:
        return _print_status(args.json)

    adapter_kwargs: Dict[str, Any] = {
        "from_ticks": bool(args.from_ticks),
        "with_orderflow": bool(args.with_orderflow),
        "price_mode": args.price_mode,
    }
    if args.instrument_id:
        adapter_kwargs["instrument_id"] = args.instrument_id
    if args.point_divisor is not None:
        adapter_kwargs["point_divisor"] = float(args.point_divisor)
    if args.local_tick_dir:
        adapter_kwargs["local_tick_dir"] = args.local_tick_dir

    try:
        report = sync_historical_data(
            symbol=args.symbol,
            timeframe=args.tf,
            days=args.days,
            source=args.source,
            resample_all=args.resample_all,
            stitch_live_tail=not args.no_stitch,
            incremental=not args.full_refresh,
            **adapter_kwargs,
        )
    except Exception as exc:
        if args.json:
            print(json.dumps({"ok": False, "error": str(exc)}, indent=2))
        else:
            print(f"[SyncMarketData] ERROR: {exc}", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps({"ok": True, **report}, indent=2))
        return 0

    print(
        f"\n[SyncMarketData] Synced {report['symbol']} via '{report['source']}' "
        f"({report['fetch_start_utc'][:10]} -> {report['fetch_end_utc'][:10]}):"
    )
    for tf_name, meta in report.get("timeframes", {}).items():
        print(
            f"  - {tf_name:<4}: {meta['rows']:>8,} bars | "
            f"{meta['start_utc'][:16]} -> {meta['end_utc'][:16]} UTC | {meta['path']}"
        )
    print("")
    return 0


if __name__ == "__main__":
    sys.exit(main())
