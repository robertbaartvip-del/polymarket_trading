"""
Repository for momentum strategy trade records.
Persists trade data for analysis and backtesting.
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

from .models import MomentumTradeRecord, utc_now


class MomentumTradeRepository:
    """Store and query momentum strategy trade records."""

    def __init__(self, db_path: str = "logs/momentum_trades.db") -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _init_db(self) -> None:
        """Initialize SQLite database schema."""
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(f"""
                CREATE TABLE IF NOT EXISTS momentum_trades (
                    trade_id TEXT PRIMARY KEY,
                    market_id TEXT,
                    side TEXT,
                    size REAL,
                    entry_executable_price REAL,
                    entry_target_price REAL,
                    entry_stop_loss REAL,
                    entry_timestamp TEXT,
                    seconds_to_expiry_at_entry REAL,
                    spread_at_entry REAL,
                    price_to_beat REAL,
                    btc_spot_entry REAL,
                    chainlink_ref_entry REAL,
                    entry_reason TEXT,
                    exit_executable_price REAL,
                    exit_timestamp TEXT,
                    exit_reason TEXT,
                    exit_seconds_to_expiry REAL,
                    target_hit BOOLEAN,
                    stop_loss_hit BOOLEAN,
                    forced_exit BOOLEAN,
                    realized_pnl_usd REAL,
                    fees_usd REAL,
                    reached_target_before_forced_exit BOOLEAN,
                    time_to_exit_sec REAL,
                    created_at TEXT
                )
            """)
            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_momentum_trades_market_id 
                ON momentum_trades(market_id)
            """)
            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_momentum_trades_exit_timestamp 
                ON momentum_trades(exit_timestamp)
            """)
            conn.commit()

    def save_trade(self, trade: MomentumTradeRecord) -> None:
        """Save a completed trade record."""
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(f"""
                INSERT OR REPLACE INTO momentum_trades VALUES (
                    ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                    ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
                )
            """, (
                trade.trade_id,
                trade.market_id,
                trade.side,
                trade.size,
                trade.entry_executable_price,
                trade.entry_target_price,
                trade.entry_stop_loss,
                trade.entry_timestamp.isoformat(),
                trade.seconds_to_expiry_at_entry,
                trade.spread_at_entry,
                trade.price_to_beat,
                trade.btc_spot_entry,
                trade.chainlink_ref_entry,
                trade.entry_reason,
                trade.exit_executable_price,
                trade.exit_timestamp.isoformat() if trade.exit_timestamp else None,
                trade.exit_reason,
                trade.exit_seconds_to_expiry,
                trade.target_hit,
                trade.stop_loss_hit,
                trade.forced_exit,
                trade.realized_pnl_usd,
                trade.fees_usd,
                trade.reached_target_before_forced_exit,
                trade.time_to_exit_sec,
                utc_now().isoformat(),
            ))
            conn.commit()

    def get_recent_trades(self, limit: int = 100) -> list[MomentumTradeRecord]:
        """Get recent completed trades."""
        with sqlite3.connect(self.db_path) as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute("""
                SELECT * FROM momentum_trades
                ORDER BY exit_timestamp DESC NULLS LAST
                LIMIT ?
            """, (limit,)).fetchall()
        
        return [_row_to_trade(row) for row in rows]

    def get_trades_for_market(self, market_id: str) -> list[MomentumTradeRecord]:
        """Get all trades for a specific market."""
        with sqlite3.connect(self.db_path) as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute("""
                SELECT * FROM momentum_trades
                WHERE market_id = ?
                ORDER BY entry_timestamp DESC
            """, (market_id,)).fetchall()
        
        return [_row_to_trade(row) for row in rows]

    def get_performance_summary(self) -> dict[str, Any]:
        """Get overall performance summary."""
        with sqlite3.connect(self.db_path) as conn:
            conn.row_factory = sqlite3.Row
            
            # Total trades
            total_count = conn.execute(
                "SELECT COUNT(*) as count FROM momentum_trades"
            ).fetchone()
            total_trades = total_count["count"] if total_count else 0
            
            # Target hits
            target_hits = conn.execute(
                "SELECT COUNT(*) as count FROM momentum_trades WHERE target_hit = 1"
            ).fetchone()
            target_hit_count = target_hits["count"] if target_hits else 0
            
            # Stop losses
            stops = conn.execute(
                "SELECT COUNT(*) as count FROM momentum_trades WHERE stop_loss_hit = 1"
            ).fetchone()
            stop_loss_count = stops["count"] if stops else 0
            
            # Forced exits
            forced = conn.execute(
                "SELECT COUNT(*) as count FROM momentum_trades WHERE forced_exit = 1"
            ).fetchone()
            forced_exit_count = forced["count"] if forced else 0
            
            # Touch target before forced exit
            touch_target = conn.execute(
                "SELECT COUNT(*) as count FROM momentum_trades "
                "WHERE reached_target_before_forced_exit = 1"
            ).fetchone()
            touch_target_count = touch_target["count"] if touch_target else 0
            
            # PnL stats
            pnl_stats = conn.execute(
                "SELECT "
                "  SUM(realized_pnl_usd) as total_pnl, "
                "  AVG(realized_pnl_usd) as avg_pnl, "
                "  MAX(realized_pnl_usd) as max_pnl, "
                "  MIN(realized_pnl_usd) as min_pnl, "
                "  COUNT(CASE WHEN realized_pnl_usd > 0 THEN 1 END) as winners, "
                "  COUNT(CASE WHEN realized_pnl_usd <= 0 THEN 1 END) as losers "
                "FROM momentum_trades WHERE exit_timestamp IS NOT NULL"
            ).fetchone()
            
            return {
                "total_trades": total_trades,
                "target_hits": target_hit_count,
                "stop_losses": stop_loss_count,
                "forced_exits": forced_exit_count,
                "reached_target_before_forced": touch_target_count,
                "success_rate_85_to_95": (
                    target_hit_count / total_trades if total_trades > 0 else 0.0
                ),
                "total_pnl_usd": pnl_stats["total_pnl"] or 0.0,
                "avg_pnl_usd": pnl_stats["avg_pnl"] or 0.0,
                "max_pnl_usd": pnl_stats["max_pnl"] or 0.0,
                "min_pnl_usd": pnl_stats["min_pnl"] or 0.0,
                "winner_count": pnl_stats["winners"] or 0,
                "loser_count": pnl_stats["losers"] or 0,
                "win_rate": (
                    (pnl_stats["winners"] or 0) / total_trades if total_trades > 0 else 0.0
                ),
            }


def _row_to_trade(row: sqlite3.Row) -> MomentumTradeRecord:
    """Convert SQL row to MomentumTradeRecord."""
    from datetime import datetime
    from .models import MomentumTradeRecord
    
    return MomentumTradeRecord(
        trade_id=row["trade_id"],
        market_id=row["market_id"],
        side=row["side"],
        size=row["size"],
        entry_executable_price=row["entry_executable_price"],
        entry_target_price=row["entry_target_price"],
        entry_stop_loss=row["entry_stop_loss"],
        entry_timestamp=datetime.fromisoformat(row["entry_timestamp"]),
        seconds_to_expiry_at_entry=row["seconds_to_expiry_at_entry"],
        spread_at_entry=row["spread_at_entry"],
        price_to_beat=row["price_to_beat"],
        btc_spot_entry=row["btc_spot_entry"],
        chainlink_ref_entry=row["chainlink_ref_entry"],
        entry_reason=row["entry_reason"],
        exit_executable_price=row["exit_executable_price"],
        exit_timestamp=datetime.fromisoformat(row["exit_timestamp"]) if row["exit_timestamp"] else None,
        exit_reason=row["exit_reason"],
        exit_seconds_to_expiry=row["exit_seconds_to_expiry"],
        target_hit=bool(row["target_hit"]),
        stop_loss_hit=bool(row["stop_loss_hit"]),
        forced_exit=bool(row["forced_exit"]),
        realized_pnl_usd=row["realized_pnl_usd"],
        fees_usd=row["fees_usd"],
        reached_target_before_forced_exit=bool(row["reached_target_before_forced_exit"]),
        time_to_exit_sec=row["time_to_exit_sec"],
    )
