#!/usr/bin/env python3
"""
tools/evaluate_portfolio.py - Evaluate multi-strategy correlation, regime orthogonality, and HRP weights.
"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from core.portfolio import evaluate_portfolio, print_ascii_report


def main() -> None:
    parser = argparse.ArgumentParser(description="Evaluate multi-strategy portfolio orthogonality & HRP weights")
    parser.add_argument("--strategies", nargs="+", required=True, help="Two or more strategy filenames in strategies/")
    parser.add_argument("--days", type=int, default=60, help="Lookback window in days (default: 60)")
    parser.add_argument("--json", action="store_true", help="Print full JSON report instead of ASCII summary")
    args = parser.parse_args()

    report = evaluate_portfolio(args.strategies, days=args.days)
    if args.json:
        print(json.dumps(report, indent=2, default=str))
    else:
        print_ascii_report(report)


if __name__ == "__main__":
    main()
