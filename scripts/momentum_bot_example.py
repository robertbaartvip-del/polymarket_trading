#!/usr/bin/env python
"""
Example: Momentum Strategy Live Bot
Demonstrates how to integrate the momentum controller into a live trading loop.

Usage:
  python scripts/momentum_bot_example.py
"""
import asyncio
import sys
from pathlib import Path

# Add src to path
sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from polymarket_bot.config import load_settings
from polymarket_bot.logger import configure_logging, TradeJournal
from polymarket_bot.market_discovery import GammaMarketDiscovery
from polymarket_bot.orderbook import PolymarketOrderBookClient
from polymarket_bot.clients.spot_coinbase import CoinbaseSpotClient
from polymarket_bot.momentum_controller import MomentumController


async def main() -> None:
    """Main bot loop with momentum strategy."""
    settings = load_settings()
    logger = configure_logging(settings.logging.log_dir, settings.logging.level)
    journal = TradeJournal(settings.logging.log_dir)
    
    # Initialize clients
    discovery = GammaMarketDiscovery(settings.api, settings.discovery)
    orderbook = PolymarketOrderBookClient(settings.api)
    spot = CoinbaseSpotClient(settings.api)
    
    # Initialize momentum controller
    momentum = MomentumController(
        settings.momentum_strategy,
        db_path=f"{settings.logging.log_dir}/momentum_trades.db",
        is_live=settings.execution.is_live,
    )
    
    logger.info("Starting momentum strategy bot (is_live=%s)", settings.execution.is_live)
    
    try:
        market = None
        
        while True:
            # Discover market
            if market is None:
                market = await discovery.find_active_btc_market()
                if market is None:
                    logger.warning("No active BTC market found, waiting...")
                    await asyncio.sleep(10)
                    continue
                logger.info("Tracking market slug=%s question=%s", market.slug, market.question)
            
            # Get market snapshot
            snapshot = await orderbook.get_market_snapshot(market)
            spot_snapshot = await spot.get_snapshot()
            
            # Evaluate entry signal
            signal = momentum.evaluate_market(
                snapshot,
                spot_snapshot,
                price_to_beat=None,  # Would come from market metadata
                chainlink_reference=None,  # Would come from oracle
            )
            
            logger.debug(
                "Signal evaluation market=%s yes_eligible=%s no_eligible=%s",
                market.slug,
                signal.yes_eligible,
                signal.no_eligible,
            )
            
            # Update current position
            position = momentum.update_position(snapshot)
            
            # Check for exit
            if position:
                should_exit, exit_reason = momentum.evaluate_exit(snapshot)
                if should_exit and exit_reason:
                    momentum.execute_exit(snapshot, exit_reason)
            
            # Try new entry if no position and signal eligible
            elif signal.recommended_side:
                size = 100.0  # Would come from risk sizing logic
                momentum.try_entry(snapshot, signal.recommended_side, size)
            
            # Sleep before next iteration
            await asyncio.sleep(settings.loop_interval_seconds)
    
    finally:
        await orderbook.close()
        logger.info("Bot shutdown complete")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\nBot stopped by user")
    except Exception as e:
        print(f"Fatal error: {e}", file=sys.stderr)
        sys.exit(1)
