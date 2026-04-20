#!/usr/bin/env python3
"""
Flexible BTC 5-Minute Trading Runner
Supports multiple strategies, modes, and risk profiles.

Usage:
    python scripts/run_flexible_trader.py --mode momentum --risk moderate
    python scripts/run_flexible_trader.py --profile scalp --paper
    python scripts/run_flexible_trader.py --profile conservative --live
"""
import asyncio
import sys
from pathlib import Path
from argparse import ArgumentParser

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from polymarket_bot.config import load_settings
from polymarket_bot.market_discovery import GammaMarketDiscovery
from polymarket_bot.orderbook import PolymarketOrderBookClient
from polymarket_bot.flexible_trader import (
    AVAILABLE_PROFILES, TradeMode, RiskLevel, EntryRules, ExitRules, PositionSizing
)


def print_profile_info(profile):
    """Pretty print profile details."""
    print(f"\n{'='*70}")
    print(f"PROFILE: {profile.name.upper()}")
    print(f"{'='*70}")
    print(f"Description: {profile.description}")
    print(f"Mode: {profile.mode.value}")
    print(f"Risk Level: {profile.risk_level.value}")
    
    print(f"\n📍 ENTRY RULES:")
    print(f"  Price Range: {profile.entry_rules.price_threshold_min:.2f} - {profile.entry_rules.price_threshold_max:.2f}")
    print(f"  Min Imbalance: {profile.entry_rules.min_imbalance:.2f}")
    print(f"  Max Spread: {profile.entry_rules.max_spread:.4f}")
    print(f"  Min Book Depth: ${profile.entry_rules.min_depth_usd:.0f}")
    print(f"  Require Momentum: {profile.entry_rules.require_momentum}")
    print(f"  Min Seconds to Expiry: {profile.entry_rules.min_seconds_to_expiry}s")
    
    print(f"\n🎯 EXIT RULES:")
    print(f"  Profit Target: {profile.exit_rules.profit_target:.2f}")
    print(f"  Stop Loss: {profile.exit_rules.stop_loss:.2f}")
    print(f"  Time-Based Exit: {profile.exit_rules.time_based_exit_seconds}s")
    if profile.exit_rules.trailing_stop_pct > 0:
        print(f"  Trailing Stop: {profile.exit_rules.trailing_stop_pct*100:.1f}%")
    print(f"  Partial Exits: {len(profile.exit_rules.partial_profit_levels)} levels")
    for price, pct in profile.exit_rules.partial_profit_levels:
        print(f"    - Exit {pct*100:.0f}% at {price:.2f}")
    
    print(f"\n💰 POSITION SIZING:")
    print(f"  Base Size: {profile.position_sizing.base_size:.0f} shares")
    print(f"  Max Risk: ${profile.position_sizing.max_position_usd:.0f}")
    print(f"  Kelly Fraction: {profile.position_sizing.kelly_fraction:.2f}")
    print(f"  Win Rate Assumption: {profile.position_sizing.win_rate_assumption*100:.0f}%")
    print(f"  Risk:Reward Ratio: 1:{1/profile.position_sizing.risk_reward_ratio:.1f}")
    print(f"\n{'='*70}\n")


async def run_trader(profile_name: str, mode: str = None, risk: str = None, live: bool = False):
    """Run the flexible trader with given profile."""
    
    # Load or create profile
    if profile_name and profile_name in AVAILABLE_PROFILES:
        profile = AVAILABLE_PROFILES[profile_name]
    else:
        print(f"❌ Unknown profile: {profile_name}")
        print(f"Available: {', '.join(AVAILABLE_PROFILES.keys())}")
        return
    
    # Override with CLI args if provided
    if mode:
        try:
            profile.mode = TradeMode(mode)
        except ValueError:
            print(f"❌ Unknown mode: {mode}")
            return
    
    if risk:
        try:
            profile.risk_level = RiskLevel(risk)
        except ValueError:
            print(f"❌ Unknown risk level: {risk}")
            return
    
    # Validate
    try:
        profile.validate()
    except AssertionError as e:
        print(f"❌ Profile validation error: {e}")
        return
    
    # Print profile
    print_profile_info(profile)
    
    # Initialize
    settings = load_settings()
    discovery = GammaMarketDiscovery(settings.api, settings.discovery)
    orderbook = PolymarketOrderBookClient(settings.api)
    
    mode_label = "LIVE" if live else "PAPER"
    print(f"🚀 Starting {mode_label} Trading Bot")
    print(f"   Profile: {profile.name}")
    print(f"   Mode: {profile.mode.value}")
    print(f"   Risk: {profile.risk_level.value}\n")
    
    try:
        # Find active BTC market
        market = await discovery.find_active_btc_market()
        print(f"📊 Found Market: {market.slug}")
        print(f"❓ Question: {market.question}")
        print(f"⏰ Expires in: {market.seconds_to_expiry:.1f}s\n")
        
        # Get snapshot
        snapshot = await orderbook.get_market_snapshot(market)
        
        # Display market conditions vs profile entry rules
        print(f"{'ENTRY ANALYSIS':^70}")
        print(f"{'─'*70}")
        
        up_book = snapshot.up.book
        down_book = snapshot.down.book
        
        print(f"UP Side:")
        print(f"  Price: {up_book.midpoint:.4f} {profile.entry_rules.price_threshold_min:.2f}-{profile.entry_rules.price_threshold_max:.2f}? {('✓ YES' if profile.entry_rules.price_threshold_min <= up_book.midpoint <= profile.entry_rules.price_threshold_max else '✗ NO')}")
        print(f"  Spread: {up_book.spread:.4f} (max: {profile.entry_rules.max_spread:.4f})? {('✓ OK' if up_book.spread <= profile.entry_rules.max_spread else '✗ TOO WIDE')}")
        print(f"  Depth: ${(up_book.best_bid_size * up_book.best_bid):.0f} (min: ${profile.entry_rules.min_depth_usd:.0f})? {('✓ OK' if (up_book.best_bid_size * up_book.best_bid) >= profile.entry_rules.min_depth_usd else '✗ TOO THIN')}")
        
        print(f"\nDOWN Side:")
        print(f"  Price: {down_book.midpoint:.4f} {profile.entry_rules.price_threshold_min:.2f}-{profile.entry_rules.price_threshold_max:.2f}? {('✓ YES' if profile.entry_rules.price_threshold_min <= down_book.midpoint <= profile.entry_rules.price_threshold_max else '✗ NO')}")
        print(f"  Spread: {down_book.spread:.4f} (max: {profile.entry_rules.max_spread:.4f})? {('✓ OK' if down_book.spread <= profile.entry_rules.max_spread else '✗ TOO WIDE')}")
        print(f"  Depth: ${(down_book.best_bid_size * down_book.best_bid):.0f} (min: ${profile.entry_rules.min_depth_usd:.0f})? {('✓ OK' if (down_book.best_bid_size * down_book.best_bid) >= profile.entry_rules.min_depth_usd else '✗ TOO THIN')}")
        
        print(f"\n{'POSITION SIZING':^70}")
        print(f"{'─'*70}")
        print(f"Base Size: {profile.position_sizing.base_size:.0f} shares")
        print(f"Est. Risk: ${profile.entry_rules.price_threshold_min:.2f} → ${profile.exit_rules.stop_loss:.2f}")
        print(f"          = ${abs(profile.entry_rules.price_threshold_min - profile.exit_rules.stop_loss) * profile.position_sizing.base_size:.2f} loss per contract")
        print(f"\n⏱️  Market expires in {market.seconds_to_expiry:.0f}s")
        print(f"   Min required: {profile.entry_rules.min_seconds_to_expiry}s {('✓ OK' if market.seconds_to_expiry >= profile.entry_rules.min_seconds_to_expiry else '✗ TOO SOON')}")
        
        print(f"\n{'─'*70}")
        print(f"Status: Ready - Waiting for entry signal...")
        print(f"        (Full trading loop not yet implemented)")
        print(f"        Use the momentum_controller + this profile externally")
        
    except Exception as e:
        print(f"❌ Error: {e}")
    finally:
        await discovery.close()
        await orderbook.close()


def list_profiles():
    """List all available profiles."""
    print(f"\n{'AVAILABLE TRADING PROFILES':^70}")
    print(f"{'─'*70}")
    for name, profile in AVAILABLE_PROFILES.items():
        print(f"\n{name.upper()}")
        print(f"  {profile.description}")
        print(f"  Risk: {profile.risk_level.value} | Mode: {profile.mode.value}")
        print(f"  Entry: {profile.entry_rules.price_threshold_min:.2f}-{profile.entry_rules.price_threshold_max:.2f} | Exit: {profile.exit_rules.stop_loss:.2f}-{profile.exit_rules.profit_target:.2f}")
    print(f"\n{'─'*70}\n")


def main():
    parser = ArgumentParser(description="Flexible BTC 5-Minute Trading Bot")
    parser.add_argument(
        "--profile",
        choices=list(AVAILABLE_PROFILES.keys()),
        default="momentum",
        help="Trading profile to use (default: momentum)"
    )
    parser.add_argument(
        "--mode",
        choices=["momentum", "contrarian", "range_bound", "scalp", "custom"],
        help="Override trading mode"
    )
    parser.add_argument(
        "--risk",
        choices=["conservative", "moderate", "aggressive"],
        help="Override risk level"
    )
    parser.add_argument(
        "--live",
        action="store_true",
        help="Run in LIVE mode (default: PAPER)"
    )
    parser.add_argument(
        "--list",
        action="store_true",
        help="List all available profiles"
    )
    
    args = parser.parse_args()
    
    if args.list:
        list_profiles()
        return
    
    asyncio.run(run_trader(args.profile, args.mode, args.risk, args.live))


if __name__ == "__main__":
    main()
