"""
Feature engine for momentum strategy.
Computes all features needed for entry/exit evaluation.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from .models import (
    BookMetrics,
    MarketSnapshot,
    OrderBookSnapshot,
    SpotSnapshot,
    utc_now,
)


class FeatureEngine:
    """Computes features for momentum strategy decisions."""

    def __init__(
        self,
        entry_threshold: float = 0.85,
        target_exit_threshold: float = 0.95,
        stop_loss_threshold: float = 0.78,
        entry_range_min: float | None = None,
        entry_range_max: float | None = None,
        target_exit_range_min: float | None = None,
        target_exit_range_max: float | None = None,
        stop_loss_range_min: float | None = None,
        stop_loss_range_max: float | None = None,
        max_spread: float = 0.03,
        min_entry_seconds_to_expiry: int = 75,
        forced_exit_seconds: int = 30,
        max_position_usd: float = 10.0,
        require_chainlink_alignment: bool = True,
        chainlink_alignment_max_diff_bps: int = 20,
        use_price_to_beat_filter: bool = True,
        price_to_beat_max_diff_bps: int = 25,
        max_book_staleness_ms: int = 2500,
        min_depth_top3_usd: float = 50.0,
        min_imbalance_for_entry: float = 0.05,
    ) -> None:
        self.entry_threshold = entry_threshold
        self.target_exit_threshold = target_exit_threshold
        self.stop_loss_threshold = stop_loss_threshold
        self.entry_range_min = entry_range_min if entry_range_min is not None else entry_threshold
        self.entry_range_max = entry_range_max if entry_range_max is not None else entry_threshold
        self.target_exit_range_min = (
            target_exit_range_min if target_exit_range_min is not None else target_exit_threshold
        )
        self.target_exit_range_max = (
            target_exit_range_max if target_exit_range_max is not None else target_exit_threshold
        )
        self.stop_loss_range_min = stop_loss_range_min if stop_loss_range_min is not None else stop_loss_threshold
        self.stop_loss_range_max = stop_loss_range_max if stop_loss_range_max is not None else stop_loss_threshold
        self.max_spread = max_spread
        self.min_entry_seconds_to_expiry = min_entry_seconds_to_expiry
        self.forced_exit_seconds = forced_exit_seconds
        self.max_position_usd = max_position_usd
        self.require_chainlink_alignment = require_chainlink_alignment
        self.chainlink_alignment_max_diff_bps = chainlink_alignment_max_diff_bps
        self.use_price_to_beat_filter = use_price_to_beat_filter
        self.price_to_beat_max_diff_bps = price_to_beat_max_diff_bps
        self.max_book_staleness_ms = max_book_staleness_ms
        self.min_depth_top3_usd = min_depth_top3_usd
        self.min_imbalance_for_entry = min_imbalance_for_entry

    def compute_features(
        self,
        market_snapshot: MarketSnapshot,
        spot_snapshot: SpotSnapshot | None,
        price_to_beat: float | None = None,
        chainlink_reference: float | None = None,
        book_last_update_ms: float = 0.0,
    ) -> dict[str, Any]:
        """
        Compute all features for entry/exit evaluation.
        Returns dict with feature values and eligibility flags.
        """
        now = utc_now()
        market = market_snapshot.market
        seconds_to_expiry = market.seconds_to_expiry or 0.0
        
        features: dict[str, Any] = {}
        
        # Basic market info
        features["market_id"] = market.market_id
        features["slug"] = market.slug
        features["seconds_to_expiry"] = seconds_to_expiry
        features["timestamp"] = now
        
        # Book metrics
        book_metrics = self._compute_book_metrics(
            market_snapshot.up.book,
            market_snapshot.down.book,
            now,
            book_last_update_ms,
        )
        features["book_metrics"] = book_metrics
        
        # Executable prices (best ask for entry, best bid for exit)
        features["executable_entry_yes"] = book_metrics.best_ask_yes
        features["executable_entry_no"] = book_metrics.best_ask_no
        features["executable_exit_yes"] = book_metrics.best_bid_yes
        features["executable_exit_no"] = book_metrics.best_bid_no
        
        # Spreads
        features["spread_yes"] = book_metrics.spread_yes
        features["spread_no"] = book_metrics.spread_no
        
        # Imbalances
        features["imbalance_yes"] = book_metrics.imbalance_yes
        features["imbalance_no"] = book_metrics.imbalance_no
        
        # Depth
        features["top3_depth_yes_usd"] = book_metrics.top3_depth_usd_yes
        features["top3_depth_no_usd"] = book_metrics.top3_depth_usd_no
        features["book_staleness_ms"] = book_metrics.staleness_ms
        
        # Spot context
        btc_spot = spot_snapshot.price if spot_snapshot else None
        features["btc_spot"] = btc_spot
        
        # Alignment metrics
        features["price_to_beat"] = price_to_beat
        features["chainlink_reference"] = chainlink_reference
        
        btc_vs_ptb_gap_bps = None
        if btc_spot is not None and price_to_beat is not None and price_to_beat > 0:
            btc_vs_ptb_gap_bps = ((btc_spot - price_to_beat) / price_to_beat) * 10000
        features["btc_vs_price_to_beat_gap_bps"] = btc_vs_ptb_gap_bps
        
        # Chainlink alignment score (0-1, higher = more aligned)
        alignment_score = self._compute_alignment_score(
            btc_spot,
            price_to_beat,
            chainlink_reference,
        )
        features["chainlink_alignment_score"] = alignment_score
        
        # Entry eligibility checks for each side
        yes_eligible, yes_blocks = self._check_entry_eligibility_side(
            "YES",
            book_metrics,
            seconds_to_expiry,
            alignment_score,
            btc_vs_ptb_gap_bps,
        )
        features["trigger_yes_eligible"] = yes_eligible
        features["yes_block_reasons"] = yes_blocks
        
        no_eligible, no_blocks = self._check_entry_eligibility_side(
            "NO",
            book_metrics,
            seconds_to_expiry,
            alignment_score,
            btc_vs_ptb_gap_bps,
        )
        features["trigger_no_eligible"] = no_eligible
        features["no_block_reasons"] = no_blocks
        
        return features

    def _compute_book_metrics(
        self,
        book_yes: OrderBookSnapshot,
        book_no: OrderBookSnapshot,
        now: datetime,
        book_last_update_ms: float,
    ) -> BookMetrics:
        """Compute order book quality metrics."""
        # Calculate staleness
        staleness_ms = max(book_last_update_ms, 0.0)
        
        # YES side
        best_bid_yes = book_yes.best_bid
        best_ask_yes = book_yes.best_ask
        spread_yes = (best_ask_yes - best_bid_yes) if (best_bid_yes and best_ask_yes) else None
        
        # Top 3 depth in USD (simplified: assume notional = price * size)
        top3_yes = sum(
            (level.price * level.size) for level in book_yes.bids[:3]
        ) + sum(
            (level.price * level.size) for level in book_yes.asks[:3]
        )
        
        # Imbalance for YES
        bid_size_yes = sum(l.size for l in book_yes.bids[:3])
        ask_size_yes = sum(l.size for l in book_yes.asks[:3])
        imbalance_yes = None
        if bid_size_yes + ask_size_yes > 0:
            imbalance_yes = (bid_size_yes - ask_size_yes) / (bid_size_yes + ask_size_yes)
        
        # NO side (symmetric)
        best_bid_no = book_no.best_bid
        best_ask_no = book_no.best_ask
        spread_no = (best_ask_no - best_bid_no) if (best_bid_no and best_ask_no) else None
        
        top3_no = sum(
            (level.price * level.size) for level in book_no.bids[:3]
        ) + sum(
            (level.price * level.size) for level in book_no.asks[:3]
        )
        
        bid_size_no = sum(l.size for l in book_no.bids[:3])
        ask_size_no = sum(l.size for l in book_no.asks[:3])
        imbalance_no = None
        if bid_size_no + ask_size_no > 0:
            imbalance_no = (bid_size_no - ask_size_no) / (bid_size_no + ask_size_no)
        
        return BookMetrics(
            best_bid_yes=best_bid_yes,
            best_ask_yes=best_ask_yes,
            best_bid_no=best_bid_no,
            best_ask_no=best_ask_no,
            spread_yes=spread_yes,
            spread_no=spread_no,
            top3_depth_usd_yes=top3_yes,
            top3_depth_usd_no=top3_no,
            imbalance_yes=imbalance_yes,
            imbalance_no=imbalance_no,
            timestamp=now,
            staleness_ms=staleness_ms,
        )

    def _check_entry_eligibility_side(
        self,
        side: str,  # "YES" or "NO"
        book_metrics: BookMetrics,
        seconds_to_expiry: float,
        alignment_score: float | None,
        btc_vs_ptb_gap_bps: float | None,
    ) -> tuple[bool, list[str]]:
        """Check if a side passes all entry filters."""
        blocks: list[str] = []
        
        if side == "YES":
            best_ask = book_metrics.best_ask_yes
            spread = book_metrics.spread_yes
            depth = book_metrics.top3_depth_usd_yes
            imbalance = book_metrics.imbalance_yes
        else:
            best_ask = book_metrics.best_ask_no
            spread = book_metrics.spread_no
            depth = book_metrics.top3_depth_usd_no
            imbalance = book_metrics.imbalance_no
        
        # 1. Executable price check
        if (
            best_ask is None
            or best_ask < self.entry_range_min
            or best_ask > self.entry_range_max
        ):
            blocks.append(
                f"best_ask_{side}={best_ask or 'None'} not_in_range="
                f"[{self.entry_range_min},{self.entry_range_max}]"
            )
        
        # 2. Spread check
        if spread is not None and spread > self.max_spread:
            blocks.append(f"spread_{side}={spread:.4f} > max_spread={self.max_spread}")
        
        # 3. Book staleness check
        if book_metrics.staleness_ms > self.max_book_staleness_ms:
            blocks.append(f"staleness={book_metrics.staleness_ms}ms > max={self.max_book_staleness_ms}ms")
        
        # 4. Time to expiry check
        if seconds_to_expiry <= self.min_entry_seconds_to_expiry:
            blocks.append(f"expiry={seconds_to_expiry}s <= min_entry={self.min_entry_seconds_to_expiry}s")
        
        # 5. Depth check
        if depth < self.min_depth_top3_usd:
            blocks.append(f"depth_{side}={depth:.2f} USD < min={self.min_depth_top3_usd:.2f} USD")
        
        # 6. Imbalance check
        if imbalance is not None and abs(imbalance) < self.min_imbalance_for_entry:
            blocks.append(f"imbalance_{side}={abs(imbalance):.4f} < min={self.min_imbalance_for_entry}")
        
        # 7. Chainlink alignment check (if enabled)
        if self.require_chainlink_alignment:
            if alignment_score is None or alignment_score < 0.5:
                blocks.append(f"alignment_score={alignment_score or 'None'} < 0.5")
        
        # 8. Price to beat alignment (if enabled)
        if self.use_price_to_beat_filter:
            if btc_vs_ptb_gap_bps is not None:
                if abs(btc_vs_ptb_gap_bps) > self.price_to_beat_max_diff_bps:
                    blocks.append(
                        f"btc_vs_ptb={btc_vs_ptb_gap_bps:.0f}bps "
                        f"exceeds max={self.price_to_beat_max_diff_bps}bps"
                    )
        
        eligible = len(blocks) == 0
        return eligible, blocks

    def _compute_alignment_score(
        self,
        btc_spot: float | None,
        price_to_beat: float | None,
        chainlink_reference: float | None,
    ) -> float | None:
        """
        Compute a 0-1 alignment score based on oracle/reference alignment.
        Returns None if insufficient data.
        """
        if btc_spot is None:
            return None
        
        # Prefer price_to_beat, fall back to chainlink_reference
        reference = price_to_beat if price_to_beat is not None else chainlink_reference
        if reference is None or reference <= 0:
            return None
        
        gap_bps = abs((btc_spot - reference) / reference * 10000)
        
        # Scoring: 0 bps = 1.0, 100 bps = 0.5, 200+ bps = 0.0
        if gap_bps <= 0:
            return 1.0
        elif gap_bps >= 200:
            return 0.0
        else:
            return 1.0 - (gap_bps / 200.0)

    def get_recommended_side(
        self,
        features: dict[str, Any],
    ) -> str | None:
        """
        Determine which side to enter if both are eligible.
        Returns "YES", "NO", or None.
        """
        if not features["trigger_yes_eligible"] and not features["trigger_no_eligible"]:
            return None
        
        if features["trigger_yes_eligible"] and not features["trigger_no_eligible"]:
            return "YES"
        
        if features["trigger_no_eligible"] and not features["trigger_yes_eligible"]:
            return "NO"
        
        # Both eligible: choose based on alignment + spread + depth
        yes_spread = features["spread_yes"] or float("inf")
        no_spread = features["spread_no"] or float("inf")
        
        yes_depth = features["top3_depth_yes_usd"] or 0.0
        no_depth = features["top3_depth_no_usd"] or 0.0
        
        # Prefer tighter spread
        if yes_spread < no_spread:
            return "YES"
        elif no_spread < yes_spread:
            return "NO"
        
        # Break ties with depth
        if yes_depth > no_depth:
            return "YES"
        else:
            return "NO"


# ============================================================================
# PROBABILITY STRATEGY FEATURE BUILDER
# ============================================================================


import math
from datetime import datetime, timezone
from collections.abc import Sequence

from .models import MarketFeatures, MarketSnapshot, SpotTick


class FeatureBuilder:
    """Builds market features for probability-based strategy."""

    def __init__(self) -> None:
        pass

    def compute_features(
        self,
        snapshot: MarketSnapshot,
        spot_samples: Sequence[SpotTick],
        chainlink_price: float,
        binance_price: float,
    ) -> MarketFeatures:
        """
        Compute all features needed for probability-based trading.

        Args:
            snapshot: Current market snapshot with orderbook and tokens
            spot_samples: Recent BTC/USD spot price history
            chainlink_price: BTC/USD price from Chainlink (truth feed)
            binance_price: BTC/USD price from Binance (lead signal)

        Returns:
            MarketFeatures dataclass with all computed fields.
        """
        # --- Market metadata ---
        seconds_to_expiry = snapshot.market.seconds_to_expiry or 0.0
        price_to_beat = 0.50  # Fixed reference for 5-min binary markets

        # --- Margin to beat ---
        margin_to_beat = chainlink_price - price_to_beat

        # --- Lead gap (Binance ahead of Chainlink) ---
        lead_gap_abs = binance_price - chainlink_price
        lead_gap_bps = (lead_gap_abs / chainlink_price * 10000.0) if chainlink_price > 0 else 0.0

        # --- Short drift (recent Chainlink movement) ---
        short_drift_bps = self._compute_short_drift(spot_samples, chainlink_price)

        # --- Volatility estimates ---
        realized_vol = self._compute_realized_vol(spot_samples)
        remaining_vol = self._compute_remaining_vol(realized_vol, seconds_to_expiry)

        # --- Z-score ---
        z_score = (
            margin_to_beat / (remaining_vol / 10000.0)
            if remaining_vol > 0
            else 0.0
        )

        # --- Order book metrics ---
        down_book = snapshot.down.book

        # Use DOWN book as reference (price prediction DOWN vs UP)
        imbalance = down_book.top_book_imbalance
        spread_absolute = down_book.spread or 0.0
        spread_bps = (
            (spread_absolute / (down_book.midpoint or 0.5) * 10000.0)
            if down_book.midpoint and down_book.midpoint > 0
            else 0.0
        )
        top_depth = min(down_book.best_bid_size, down_book.best_ask_size) * (down_book.midpoint or 0.5)

        # --- Staleness ---
        now = datetime.now(timezone.utc)
        staleness_ms = (now - down_book.timestamp).total_seconds() * 1000.0

        return MarketFeatures(
            price_to_beat=price_to_beat,
            seconds_to_expiry=seconds_to_expiry,
            chainlink_price=chainlink_price,
            binance_price=binance_price,
            margin_to_beat=margin_to_beat,
            lead_gap_bps=lead_gap_bps,
            short_drift_bps=short_drift_bps,
            realized_volatility_bps=realized_vol,
            remaining_volatility_bps=remaining_vol,
            z_score=z_score,
            book_imbalance=imbalance,
            spread_bps=spread_bps,
            top_depth_usd=top_depth,
            spread_absolute=spread_absolute,
            staleness_ms=staleness_ms,
        )

    @staticmethod
    def _compute_short_drift(spot_samples: Sequence[SpotTick], current_price: float) -> float:
        """
        Compute short-term drift (recent change) in bps.
        Uses last 2-3 samples to detect direction.
        """
        if len(spot_samples) < 2:
            return 0.0

        # Last 3 samples, or all if fewer available
        short_window = list(spot_samples[-3:])
        if len(short_window) < 2:
            return 0.0

        start_price = short_window[0].price
        end_price = short_window[-1].price

        if start_price <= 0:
            return 0.0

        drift_bps = ((end_price - start_price) / start_price) * 10000.0
        return drift_bps

    @staticmethod
    def _compute_realized_vol(spot_samples: Sequence[SpotTick]) -> float:
        """
        Compute realized volatility from recent samples (in bps).
        Uses log returns and standard deviation.
        Range: typically 0-5000 bps for crypto.
        """
        if len(spot_samples) < 2:
            return 0.0

        # Use last 20 samples or all available
        window = list(spot_samples[-20:])
        if len(window) < 2:
            return 0.0

        log_returns = []
        for i in range(1, len(window)):
            prev_price = window[i - 1].price
            curr_price = window[i].price
            if prev_price > 0:
                log_ret = math.log(curr_price / prev_price)
                log_returns.append(log_ret)

        if not log_returns:
            return 0.0

        mean_ret = sum(log_returns) / len(log_returns)
        variance = sum((r - mean_ret) ** 2 for r in log_returns) / len(log_returns)
        std_dev = math.sqrt(variance)

        # Convert to bps (scale by sqrt of samples per year)
        # For spot samples every ~1 second, scale by sqrt(300) for 5-min window
        vol_bps = std_dev * 10000.0 * math.sqrt(300.0)

        return max(0.0, min(vol_bps, 5000.0))  # Cap at 5000 bps

    @staticmethod
    def _compute_remaining_vol(realized_vol_bps: float, seconds_to_expiry: float) -> float:
        """
        Estimate remaining volatility until market expiry (in bps).
        Simple model: remaining_vol = realized_vol * sqrt(seconds_remaining / seconds_in_window).
        For 5-min market, seconds_in_window ≈ 300.
        """
        if seconds_to_expiry <= 0 or realized_vol_bps <= 0:
            return 50.0  # Floor: 0.5% volatility minimum

        # Assume realized vol is over a ~5 min historical window
        window_seconds = 300.0
        time_factor = math.sqrt(max(0.0, seconds_to_expiry) / window_seconds)
        remaining = realized_vol_bps * time_factor

        # Floor at 50 bps (0.5%)
        return max(50.0, remaining)

