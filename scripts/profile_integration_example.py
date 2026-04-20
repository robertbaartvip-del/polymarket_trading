#!/usr/bin/env python3
"""
Integration Example: Using Flexible Profiles with MomentumController

Shows how to apply flexible trading profiles to your existing momentum trading system.
"""
import asyncio
import sys
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from polymarket_bot.config import load_settings, MomentumStrategySettings
from polymarket_bot.flexible_trader import AVAILABLE_PROFILES, TradeProfile
from polymarket_bot.momentum_controller import MomentumController
from polymarket_bot.market_discovery import GammaMarketDiscovery
from polymarket_bot.orderbook import PolymarketOrderBookClient


def apply_profile_to_settings(profile: TradeProfile, base_settings: MomentumStrategySettings) -> MomentumStrategySettings:
    """
    Apply flexible profile settings to MomentumStrategySettings.
    
    This bridges the flexible_trader profiles with your existing momentum strategy.
    Uses dataclasses.replace() to create a new settings object with profile overrides.
    """
    entry = profile.entry_rules
    exit = profile.exit_rules
    sizing = profile.position_sizing
    
    # Use dataclasses.replace to create a new settings with profile values
    return replace(
        base_settings,
        # Entry configuration (profile-based)
        entry_range_min=entry.price_threshold_min,
        entry_range_max=entry.price_threshold_max,
        
        # Exit configuration (profile-based)
        target_exit_range_min=exit.profit_target,
        target_exit_range_max=exit.profit_target + 0.02,
        stop_loss_range_min=exit.stop_loss - 0.02,
        stop_loss_range_max=exit.stop_loss,
        
        # Risk management (profile-based)
        max_position_usd=sizing.max_position_usd,
        forced_exit_seconds=exit.time_based_exit_seconds,
        
        # Filters (profile-based)
        max_spread=entry.max_spread,
        min_depth_top3_usd=entry.min_depth_usd,
        min_imbalance_for_entry=entry.min_imbalance,
        min_entry_seconds_to_expiry=entry.min_seconds_to_expiry,
    )


async def demo_profile_selection():
    """
    Demo: Show how to select and apply different profiles.
    """
    settings = load_settings()
    
    print("\n" + "="*70)
    print("FLEXIBLE TRADING PROFILE SELECTOR")
    print("="*70)
    
    # Show available profiles
    print("\nAvailable Profiles:")
    for i, (name, profile) in enumerate(AVAILABLE_PROFILES.items(), 1):
        risk = profile.risk_level.value
        mode = profile.mode.value
        print(f"  {i}. {name:15} | Risk: {risk:12} | Mode: {mode}")
    
    # For demo, use conservative profile
    profile_name = "conservative"
    profile = AVAILABLE_PROFILES[profile_name]
    
    print(f"\n📊 Selected Profile: {profile_name.upper()}")
    print(f"   {profile.description}")
    
    settings_modified = apply_profile_to_settings(profile, settings.momentum_strategy)
    
    print(f"\n✅ Applied to MomentumStrategySettings:")
    print(f"   Entry Range: {settings_modified.entry_range_min:.2f} - {settings_modified.entry_range_max:.2f}")
    print(f"   Exit Target: {settings_modified.target_exit_range_min:.2f}")
    print(f"   Stop Loss: {settings_modified.stop_loss_range_max:.2f}")
    print(f"   Max Risk: ${settings_modified.max_position_usd:.0f}")
    print(f"   Time Exit: {settings_modified.forced_exit_seconds}s")
    
    # Initialize with profiles
    print(f"\n🚀 Creating MomentumController with {profile_name} profile...")
    
    try:
        momentum = MomentumController(
            settings=settings_modified,
            db_path=f"logs/momentum_trades_{profile_name}.db",
            is_live=False,
        )
        
        discovery = GammaMarketDiscovery(settings.api, settings.discovery)
        orderbook = PolymarketOrderBookClient(settings.api)
        
        # Get market snapshot
        market = await discovery.find_active_btc_market()
        snapshot = await orderbook.get_market_snapshot(market)
        
        # Evaluate with profile settings
        signal = momentum.evaluate_market(snapshot)
        
        print(f"\n📍 Market Evaluation (using {profile_name}):")
        print(f"   Market: {market.slug}")
        print(f"   YES Eligible: {signal.yes_eligible}")
        print(f"   NO Eligible: {signal.no_eligible}")
        print(f"   Recommended: {signal.recommended_side}")
        print(f"   Book Metrics: bid_yes={signal.book_metrics.best_bid_yes:.4f}, ask_yes={signal.book_metrics.best_ask_yes:.4f}")
        
        await discovery.close()
        await orderbook.close()
        
    except Exception as e:
        print(f"❌ Error: {e}")


async def demo_dynamic_profile_switch():
    """
    Demo: Show how to switch between profiles based on market conditions.
    """
    print("\n" + "="*70)
    print("DYNAMIC PROFILE SWITCHING")
    print("="*70)
    
    settings = load_settings()
    
    discovery = GammaMarketDiscovery(settings.api, settings.discovery)
    orderbook = PolymarketOrderBookClient(settings.api)
    
    try:
        market = await discovery.find_active_btc_market()
        snapshot = await orderbook.get_market_snapshot(market)
        
        up_spread = snapshot.up.book.spread or 1.0
        down_spread = snapshot.down.book.spread or 1.0
        avg_spread = (up_spread + down_spread) / 2
        
        print(f"\n📊 Current Market Conditions:")
        print(f"   Average Spread: {avg_spread:.4f}")
        
        # Select profile based on spread
        if avg_spread < 0.02:
            profile_name = "scalp"
            print(f"   → Tight spreads detected, using {profile_name} profile")
        elif avg_spread < 0.05:
            profile_name = "momentum"
            print(f"   → Normal spreads, using {profile_name} profile")
        else:
            profile_name = "conservative"
            print(f"   → Wide spreads, using {profile_name} profile (less risk)")
        
        profile = AVAILABLE_PROFILES[profile_name]
        modified_settings = apply_profile_to_settings(profile, settings.momentum_strategy)
        
        print(f"\n✅ Dynamic Switch Complete")
        print(f"   Selected: {profile_name}")
        print(f"   Max Position: ${modified_settings.max_position_usd:.0f}")
        
    finally:
        await discovery.close()
        await orderbook.close()


async def main():
    """Run demos."""
    print("\n" + "▓"*70)
    print("FLEXIBLE BTC 5-MIN TRADING - INTEGRATION EXAMPLES")
    print("▓"*70)
    
    # Demo 1: Profile Selection
    await demo_profile_selection()
    
    # Demo 2: Dynamic Switching
    await demo_dynamic_profile_switch()
    
    print("\n" + "="*70)
    print("✅ Integration Examples Complete")
    print("="*70)
    print("\nNext Steps:")
    print("1. Choose a profile: momentum, contrarian, scalp, conservative, aggressive")
    print("2. Customize as needed in flexible_trader.py")
    print("3. Pass modified settings to MomentumController")
    print("4. Run with: python scripts/run_flexible_trader.py --profile <name>")
    print("\n")


if __name__ == "__main__":
    asyncio.run(main())
