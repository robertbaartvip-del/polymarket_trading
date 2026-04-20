#!/usr/bin/env python
"""
Backtest script for momentum strategy.
Usage:
  python scripts/backtest_momentum.py --db logs/momentum_trades.db
  python scripts/backtest_momentum.py --db logs/momentum_trades.db --market-id <market-id>
"""
import argparse
import json
import sys
from pathlib import Path

# Add src to path
sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from polymarket_bot.momentum_repository import MomentumTradeRepository
from polymarket_bot.backtest_service import BacktestService


def main() -> None:
    parser = argparse.ArgumentParser(description="Backtest momentum strategy")
    parser.add_argument(
        "--db",
        default="logs/momentum_trades.db",
        help="Path to momentum trades database",
    )
    parser.add_argument(
        "--market-id",
        help="Filter by market ID",
    )
    parser.add_argument(
        "--pretty",
        action="store_true",
        help="Pretty-print JSON output",
    )
    
    args = parser.parse_args()
    
    db_path = Path(args.db)
    if not db_path.exists():
        print(f"ERROR: Database not found: {db_path}", file=sys.stderr)
        sys.exit(1)
    
    repo = MomentumTradeRepository(str(db_path))
    service = BacktestService(repo)
    
    if args.market_id:
        trades = repo.get_trades_for_market(args.market_id)
        print(f"Found {len(trades)} trades for market {args.market_id}")
    else:
        summary = repo.get_performance_summary()
        print(f"Found {summary['total_trades']} total trades in database")
        trades = None
    
    results = service.run_strategy_backtest(trades)
    
    if args.pretty:
        print(json.dumps(results, indent=2))
    else:
        print(json.dumps(results))


if __name__ == "__main__":
    main()
