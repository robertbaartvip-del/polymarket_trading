"""
Flexible BTC 5-Minute Trading Framework
Provides customizable trading modes, entry/exit rules, and risk management.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Callable, Optional


class TradeMode(Enum):
    """Available trading modes for BTC 5-min markets."""
    MOMENTUM = "momentum"          # Trend-following momentum strategy
    CONTRARIAN = "contrarian"      # Mean-reversion contrarian strategy
    RANGE_BOUND = "range_bound"    # Range breakout strategy
    SCALP = "scalp"                # Quick micro-moves scalping
    CUSTOM = "custom"              # User-defined strategy


class RiskLevel(Enum):
    """Risk/reward profiles."""
    CONSERVATIVE = "conservative"
    MODERATE = "moderate"
    AGGRESSIVE = "aggressive"


@dataclass
class EntryRules:
    """Defines when to enter a trade."""
    price_threshold_min: float = 0.80   # Don't buy below this
    price_threshold_max: float = 0.90   # Don't buy above this
    min_imbalance: float = 0.15         # Min order book imbalance to trigger
    max_spread: float = 0.02            # Max spread tolerance
    min_depth_usd: float = 500.0        # Min book depth required
    require_momentum: bool = True       # Require momentum signal
    lookback_seconds: int = 30          # Check price momentum over period
    min_seconds_to_expiry: int = 45     # Don't enter if < X seconds to market end


@dataclass
class ExitRules:
    """Defines when to exit a trade."""
    profit_target: float = 0.95         # Exit at this price (take profit)
    stop_loss: float = 0.70             # Exit at this price (stop loss)
    time_based_exit_seconds: int = 120  # Force exit after X seconds
    trailing_stop_pct: float = 0.02     # Trail stop by this % (0 = disabled)
    partial_profit_levels: list[tuple[float, float]] = field(
        default_factory=lambda: [
            (0.92, 0.25),   # Exit 25% at 0.92
            (0.95, 0.50),   # Exit 50% at 0.95
        ]
    )


@dataclass
class PositionSizing:
    """Risk management for position sizing."""
    base_size: float = 100.0           # Base position size (shares)
    max_position_usd: float = 500.0    # Max $ risk per trade
    kelly_fraction: float = 0.25       # Kelly criterion fraction (0.25 = 1/4 Kelly)
    win_rate_assumption: float = 0.55  # Assumed win rate for sizing
    risk_reward_ratio: float = 1.0     # Risk:Reward ratio (1:2 = 0.5)
    pyramid_enabled: bool = False      # Enable pyramiding on winners
    max_pyramid_orders: int = 1        # Max additional positions


@dataclass
class TradeProfile:
    """Complete trading profile configuration."""
    name: str
    mode: TradeMode
    risk_level: RiskLevel
    entry_rules: EntryRules = field(default_factory=EntryRules)
    exit_rules: ExitRules = field(default_factory=ExitRules)
    position_sizing: PositionSizing = field(default_factory=PositionSizing)
    description: str = ""
    enabled: bool = True
    
    def validate(self) -> bool:
        """Validate profile configuration."""
        assert self.entry_rules.price_threshold_min > 0, "Entry min price must be > 0"
        assert self.entry_rules.price_threshold_max < 1.0, "Entry max price must be < 1.0"
        assert self.entry_rules.price_threshold_min < self.entry_rules.price_threshold_max
        assert self.exit_rules.stop_loss < self.exit_rules.profit_target
        assert self.position_sizing.base_size > 0, "Position size must be > 0"
        return True


# ============================================================================
# PRE-CONFIGURED STRATEGIES
# ============================================================================

MOMENTUM_PROFILE = TradeProfile(
    name="momentum",
    mode=TradeMode.MOMENTUM,
    risk_level=RiskLevel.MODERATE,
    description="Trend-following momentum strategy for 5-min BTC markets",
    entry_rules=EntryRules(
        price_threshold_min=0.80,
        price_threshold_max=0.90,
        min_imbalance=0.15,
        max_spread=0.015,
        min_depth_usd=750.0,
        require_momentum=True,
        lookback_seconds=30,
        min_seconds_to_expiry=45,
    ),
    exit_rules=ExitRules(
        profit_target=0.95,
        stop_loss=0.78,
        time_based_exit_seconds=120,
        partial_profit_levels=[(0.92, 0.30), (0.95, 0.70)],
    ),
    position_sizing=PositionSizing(
        base_size=100.0,
        max_position_usd=500.0,
        kelly_fraction=0.25,
        win_rate_assumption=0.55,
    ),
)

CONTRARIAN_PROFILE = TradeProfile(
    name="contrarian",
    mode=TradeMode.CONTRARIAN,
    risk_level=RiskLevel.MODERATE,
    description="Mean-reversion contrarian strategy (fade extremes)",
    entry_rules=EntryRules(
        price_threshold_min=0.50,
        price_threshold_max=0.52,
        min_imbalance=0.25,  # Only on extreme imbalance
        max_spread=0.02,
        min_depth_usd=500.0,
        require_momentum=False,
        lookback_seconds=60,
        min_seconds_to_expiry=30,
    ),
    exit_rules=ExitRules(
        profit_target=0.90,
        stop_loss=0.35,
        time_based_exit_seconds=180,
        partial_profit_levels=[(0.70, 0.50), (0.90, 0.50)],
    ),
    position_sizing=PositionSizing(
        base_size=75.0,
        max_position_usd=375.0,
        kelly_fraction=0.20,
        win_rate_assumption=0.50,
    ),
)

SCALP_PROFILE = TradeProfile(
    name="scalp",
    mode=TradeMode.SCALP,
    risk_level=RiskLevel.CONSERVATIVE,
    description="Quick micro-move scalping (2-5% targets, tight stops)",
    entry_rules=EntryRules(
        price_threshold_min=0.85,
        price_threshold_max=0.90,
        min_imbalance=0.10,
        max_spread=0.01,
        min_depth_usd=1000.0,
        require_momentum=True,
        lookback_seconds=10,
        min_seconds_to_expiry=60,
    ),
    exit_rules=ExitRules(
        profit_target=0.88,
        stop_loss=0.83,
        time_based_exit_seconds=60,
        partial_profit_levels=[(0.87, 0.50), (0.88, 0.50)],
    ),
    position_sizing=PositionSizing(
        base_size=200.0,
        max_position_usd=300.0,
        kelly_fraction=0.15,
        win_rate_assumption=0.60,
    ),
)

CONSERVATIVE_PROFILE = TradeProfile(
    name="conservative",
    mode=TradeMode.MOMENTUM,
    risk_level=RiskLevel.CONSERVATIVE,
    description="Conservative low-drawdown strategy (high win rate)",
    entry_rules=EntryRules(
        price_threshold_min=0.82,
        price_threshold_max=0.88,
        min_imbalance=0.20,
        max_spread=0.010,
        min_depth_usd=1200.0,
        require_momentum=True,
        lookback_seconds=45,
        min_seconds_to_expiry=50,
    ),
    exit_rules=ExitRules(
        profit_target=0.92,
        stop_loss=0.75,
        time_based_exit_seconds=90,
        partial_profit_levels=[(0.90, 0.40), (0.92, 0.60)],
    ),
    position_sizing=PositionSizing(
        base_size=50.0,
        max_position_usd=250.0,
        kelly_fraction=0.20,
        win_rate_assumption=0.65,
    ),
)

AGGRESSIVE_PROFILE = TradeProfile(
    name="aggressive",
    mode=TradeMode.MOMENTUM,
    risk_level=RiskLevel.AGGRESSIVE,
    description="Aggressive growth strategy (high risk/reward)",
    entry_rules=EntryRules(
        price_threshold_min=0.75,
        price_threshold_max=0.95,
        min_imbalance=0.10,
        max_spread=0.025,
        min_depth_usd=300.0,
        require_momentum=True,
        lookback_seconds=20,
        min_seconds_to_expiry=40,
    ),
    exit_rules=ExitRules(
        profit_target=1.00,
        stop_loss=0.65,
        time_based_exit_seconds=150,
        partial_profit_levels=[(0.88, 0.20), (0.95, 0.50), (1.00, 0.30)],
    ),
    position_sizing=PositionSizing(
        base_size=300.0,
        max_position_usd=800.0,
        kelly_fraction=0.30,
        win_rate_assumption=0.50,
    ),
)

# Registry of all available profiles
AVAILABLE_PROFILES = {
    "momentum": MOMENTUM_PROFILE,
    "contrarian": CONTRARIAN_PROFILE,
    "scalp": SCALP_PROFILE,
    "conservative": CONSERVATIVE_PROFILE,
    "aggressive": AGGRESSIVE_PROFILE,
}
