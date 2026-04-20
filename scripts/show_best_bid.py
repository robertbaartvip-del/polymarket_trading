#!/usr/bin/env python3
"""
Quick script to display best bid/ask from the Polymarket order book.
"""
import asyncio
import sys
from pathlib import Path

# Add src to path
sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from polymarket_bot.config import load_settings
from polymarket_bot.market_discovery import GammaMarketDiscovery
from polymarket_bot.orderbook import PolymarketOrderBookClient


async def main():
    settings = load_settings()
    discovery = GammaMarketDiscovery(settings.api, settings.discovery)
    orderbook = PolymarketOrderBookClient(settings.api)
    
    try:
        # Find active BTC market
        market = await discovery.find_active_btc_market()
        print(f"\n📊 Market: {market.slug}")
        print(f"❓ Question: {market.question}")
        print(f"⏰ Seconds to expiry: {market.seconds_to_expiry}\n")
        
        # Get snapshot
        snapshot = await orderbook.get_market_snapshot(market)
        
        # Display UP side
        up_book = snapshot.up.book
        print("─" * 60)
        print(f"{'UP (YES) Side':^60}")
        print("─" * 60)
        print(f"Best Bid:   {up_book.best_bid:.6f} (size: {up_book.best_bid_size:.2f})")
        print(f"Best Ask:   {up_book.best_ask:.6f} (size: {up_book.best_ask_size:.2f})")
        print(f"Spread:     {up_book.spread:.6f}")
        print(f"Midpoint:   {up_book.midpoint:.6f}")
        print(f"Recent Price: {snapshot.up.recent_price:.6f}")
        
        # Display DOWN side
        down_book = snapshot.down.book
        print("\n" + "─" * 60)
        print(f"{'DOWN (NO) Side':^60}")
        print("─" * 60)
        print(f"Best Bid:   {down_book.best_bid:.6f} (size: {down_book.best_bid_size:.2f})")
        print(f"Best Ask:   {down_book.best_ask:.6f} (size: {down_book.best_ask_size:.2f})")
        print(f"Spread:     {down_book.spread:.6f}")
        print(f"Midpoint:   {down_book.midpoint:.6f}")
        print(f"Recent Price: {snapshot.down.recent_price:.6f}")
        print("─" * 60 + "\n")
        
    finally:
        await discovery.close()
        await orderbook.close()


if __name__ == "__main__":
    asyncio.run(main())
