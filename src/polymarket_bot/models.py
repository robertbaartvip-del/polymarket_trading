from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import re
from typing import Any, Literal


Side = Literal["BUY", "SELL"]
TokenLabel = Literal["UP", "DOWN"]
OrderType = Literal["GTC", "GTD", "FAK", "FOK"]


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


@dataclass(slots=True)
class OrderBookLevel:
    price: float
    size: float


@dataclass(slots=True)
class OrderBookSnapshot:
    token_id: str
    market_id: str
    timestamp: datetime
    bids: list[OrderBookLevel]
    asks: list[OrderBookLevel]
    last_trade_price: float | None
    tick_size: float
    min_order_size: float
    neg_risk: bool

    @property
    def best_bid(self) -> float | None:
        return self.bids[0].price if self.bids else None

    @property
    def best_bid_size(self) -> float:
        return self.bids[0].size if self.bids else 0.0

    @property
    def best_ask(self) -> float | None:
        return self.asks[0].price if self.asks else None

    @property
    def best_ask_size(self) -> float:
        return self.asks[0].size if self.asks else 0.0

    @property
    def midpoint(self) -> float | None:
        if self.best_bid is None or self.best_ask is None:
            return None
        return (self.best_bid + self.best_ask) / 2.0

    @property
    def spread(self) -> float | None:
        if self.best_bid is None or self.best_ask is None:
            return None
        return self.best_ask - self.best_bid

    @property
    def top_book_depth(self) -> float:
        return min(self.best_bid_size, self.best_ask_size)

    @property
    def top_book_imbalance(self) -> float:
        total = self.best_bid_size + self.best_ask_size
        if total <= 0:
            return 0.0
        return (self.best_bid_size - self.best_ask_size) / total


@dataclass(slots=True)
class TokenMarketState:
    label: TokenLabel
    token_id: str
    book: OrderBookSnapshot
    recent_price: float | None
    price_timestamp: datetime | None

    @property
    def reference_price(self) -> float | None:
        return self.book.midpoint or self.recent_price or self.book.last_trade_price


@dataclass(slots=True)
class DiscoveredMarket:
    market_id: str
    condition_id: str
    question: str
    slug: str
    start_time: datetime | None
    end_time: datetime | None
    up_token_id: str
    down_token_id: str
    tick_size: float
    min_order_size: float
    neg_risk: bool
    accepting_orders: bool
    raw: dict[str, Any] = field(repr=False)

    @property
    def seconds_to_expiry(self) -> float | None:
        if self.end_time is None:
            return None
        return (self.end_time - utc_now()).total_seconds()


@dataclass(slots=True)
class MarketSnapshot:
    market: DiscoveredMarket
    up: TokenMarketState
    down: TokenMarketState
    captured_at: datetime

    def state_for(self, label: TokenLabel) -> TokenMarketState:
        return self.up if label == "UP" else self.down


@dataclass(slots=True)
class SpotTick:
    price: float
    timestamp: datetime


@dataclass(slots=True)
class SpotSnapshot:
    product_id: str
    price: float
    bid: float | None
    ask: float | None
    timestamp: datetime


@dataclass(slots=True)
class MarketFeatures:
    """Computed features for probability-based trading decision."""
    # Market metadata
    price_to_beat: float
    seconds_to_expiry: float

    # Price feeds
    chainlink_price: float
    binance_price: float

    # Derived metrics
    margin_to_beat: float  # chainlink - price_to_beat
    lead_gap_bps: float  # (binance - chainlink) / chainlink * 10000
    short_drift_bps: float  # recent chainlink change in bps

    # Volatility
    realized_volatility_bps: float  # historical vol
    remaining_volatility_bps: float  # expected remaining vol until expiry

    # Probability signals
    z_score: float  # (chainlink - price_to_beat) / remaining_vol_bps

    # Order book
    book_imbalance: float  # [-1, 1], positive = more bids
    spread_bps: float  # spread as bps of midpoint
    top_depth_usd: float  # best level notional USD
    spread_absolute: float  # absolute spread

    # Freshness
    staleness_ms: float  # how old is the orderbook


@dataclass(slots=True)
class TradeSignal:
    buy_label: TokenLabel
    token_id: str
    setup: str
    entry_price: float
    target_price: float
    stop_price: float
    expected_edge: float
    estimated_cost: float
    confidence: float
    thesis: str
    invalidate_on_spot_breakout: bool
    post_only: bool
    expires_at: datetime
    diagnostics: dict[str, Any] = field(default_factory=dict)
    # New fields for probability strategy
    fair_probability: float | None = None  # p_up or p_down
    executable_entry: float | None = None  # actual executable price
    executable_exit: float | None = None  # exit price available
    edge_bps: float | None = None  # edge in basis points
    reason_code: str | None = None  # coded reason for decision


@dataclass(slots=True)
class StrategyDecision:
    signal: TradeSignal | None
    skip_reason: str | None
    diagnostics: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class ExitDecision:
    side: Side
    price: float
    post_only: bool
    reason: str


@dataclass(slots=True)
class OrderIntent:
    token_id: str
    side: Side
    price: float
    size: float
    post_only: bool
    reason: str
    order_type: OrderType = "GTC"
    expires_at: datetime | None = None
    client_order_id: str | None = None


@dataclass(slots=True)
class ExecutionReport:
    order_id: str
    status: str
    token_id: str
    side: Side
    price: float
    size: float
    post_only: bool
    created_at: datetime
    order_type: OrderType = "GTC"
    filled_size: float = 0.0
    remaining_size: float | None = None
    liquidity_role: Literal["maker", "taker"] | None = None
    fee_amount: float = 0.0
    rebate_amount: float = 0.0
    acknowledged_at: datetime | None = None
    client_order_id: str | None = None
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class Position:
    market_id: str
    label: TokenLabel
    token_id: str
    size: float
    entry_price: float
    target_price: float
    stop_price: float
    thesis: str
    entered_at: datetime
    expires_at: datetime
    entry_order_id: str
    exit_order_id: str | None = None
    maker_intended: bool = True
    filled: bool = False
    closed: bool = False
    realized_pnl: float | None = None
    filled_size: float = 0.0
    closed_size: float = 0.0
    avg_entry_price: float | None = None
    avg_exit_price: float | None = None
    fees_paid: float = 0.0
    rebates_earned: float = 0.0
    maker_fills: int = 0
    taker_fills: int = 0
    last_update_at: datetime | None = None

    def pnl_at(self, exit_price: float) -> float:
        reference_entry = self.avg_entry_price if self.avg_entry_price is not None else self.entry_price
        open_size = self.filled_size if self.filled_size > 0 else self.size
        return (exit_price - reference_entry) * open_size

    def unrealized_pnl_at(self, mark_price: float) -> float:
        reference_entry = self.avg_entry_price if self.avg_entry_price is not None else self.entry_price
        open_size = max(self.filled_size - self.closed_size, 0.0)
        return (mark_price - reference_entry) * open_size

    def apply_fill(self, fill: ExecutionReport) -> None:
        fill_size = max(fill.filled_size, 0.0)
        if fill_size <= 0:
            return

        self.last_update_at = fill.acknowledged_at or fill.created_at
        self.fees_paid += fill.fee_amount
        self.rebates_earned += fill.rebate_amount
        if fill.liquidity_role == "maker":
            self.maker_fills += 1
        elif fill.liquidity_role == "taker":
            self.taker_fills += 1

        if fill.side == "BUY":
            previous_cost = (self.avg_entry_price or 0.0) * self.filled_size
            self.filled_size += fill_size
            self.avg_entry_price = (previous_cost + (fill.price * fill_size)) / self.filled_size
            self.filled = self.filled_size >= self.size
            return

        previous_exit_value = (self.avg_exit_price or 0.0) * self.closed_size
        self.closed_size += fill_size
        self.avg_exit_price = (previous_exit_value + (fill.price * fill_size)) / self.closed_size
        self.closed = self.closed_size >= max(self.filled_size, self.size)

    def is_expired(self, now: datetime | None = None) -> bool:
        check_time = now or utc_now()
        return check_time >= self.expires_at

    @classmethod
    def from_signal(
        cls,
        market_id: str,
        signal: TradeSignal,
        size: float,
        order_id: str,
    ) -> "Position":
        now = utc_now()
        return cls(
            market_id=market_id,
            label=signal.buy_label,
            token_id=signal.token_id,
            size=size,
            entry_price=signal.entry_price,
            target_price=signal.target_price,
            stop_price=signal.stop_price,
            thesis=signal.thesis,
            entered_at=now,
            expires_at=signal.expires_at,
            entry_order_id=order_id,
            maker_intended=signal.post_only,
            last_update_at=now,
        )


@dataclass(slots=True)
class RiskSnapshot:
    daily_realized_pnl: float
    consecutive_losses: int
    blocked: bool
    reason: str | None


@dataclass(slots=True)
class InfrastructureStatus:
    geoblock_ok: bool
    market_ws_healthy: bool
    clock_skew_seconds: float
    book_staleness_seconds: float
    ack_latency_ms: float | None
    cancel_latency_ms: float | None
    exchange_state_aligned: bool
    reasons: tuple[str, ...] = ()

    @property
    def degraded(self) -> bool:
        return bool(self.reasons)


@dataclass(slots=True)
class EntryGateResult:
    allowed: bool
    reason: str | None
    details: dict[str, Any] = field(default_factory=dict)


# ============================================================================
# MOMENTUM STRATEGY TYPES
# ============================================================================


@dataclass(slots=True)
class BookMetrics:
    """Order book quality metrics used for entry/exit decisions."""
    best_bid_yes: float | None
    best_ask_yes: float | None
    best_bid_no: float | None
    best_ask_no: float | None
    spread_yes: float | None
    spread_no: float | None
    top3_depth_usd_yes: float  # sum of top 3 bid+ask levels in USD
    top3_depth_usd_no: float
    imbalance_yes: float | None  # (bid_size - ask_size) / (bid + ask)
    imbalance_no: float | None
    timestamp: datetime
    staleness_ms: float = 0.0  # ms since last update


@dataclass(slots=True)
class MomentumStrategySignal:
    """Signal to enter momentum strategy position."""
    market_id: str
    yes_eligible: bool  # all entry filters pass for YES side
    no_eligible: bool  # all entry filters pass for NO side
    recommended_side: Literal["YES", "NO", None]  # favored side if both eligible
    book_metrics: BookMetrics
    price_to_beat: float | None
    btc_spot_price: float | None
    btc_vs_reference_gap_bps: float | None  # (btc - reference) / reference * 10000
    chainlink_alignment_score: float | None  # 0.0-1.0, how aligned direction is
    seconds_to_expiry: float
    signal_timestamp: datetime
    reasons_yes_blocked: list[str] = field(default_factory=list)
    reasons_no_blocked: list[str] = field(default_factory=list)


@dataclass(slots=True)
class MomentumPosition:
    """Tracks state of a momentum strategy position with executable pricing."""
    position_id: str
    market_id: str
    side: Literal["YES", "NO"]  # the side we hold
    size: float
    entry_executable_price: float  # best ask we paid (or simulated)
    entry_price_target: float  # the target we're aiming for (e.g., 0.95)
    entry_stop_loss: float  # the stop loss threshold
    entry_timestamp: datetime
    seconds_to_expiry_at_entry: float
    spread_at_entry: float | None
    price_to_beat_at_entry: float | None
    btc_spot_at_entry: float | None
    chainlink_ref_at_entry: float | None
    entry_reason: str  # e.g., "best_ask_0.85"
    
    # Exit tracking
    exit_timestamp: datetime | None = None
    exit_executable_price: float | None = None  # best bid we got
    exit_reason: Literal["target_hit", "stop_loss", "forced_exit", "reverse_signal", "manual", None] = None
    exit_seconds_to_expiry: float | None = None
    unrealized_pnl: float = 0.0
    realized_pnl: float | None = None
    target_hit: bool = False
    stop_loss_hit: bool = False
    forced_exit: bool = False
    
    # Paper execution tracking
    filled: bool = False
    filled_size: float = 0.0
    avg_fill_price: float | None = None
    # Live CLOB order ids (set by main loop when POLY_TRADING_MODE=live)
    entry_order_id: str | None = None
    exit_order_id: str | None = None
    exit_order_reason: Literal["target_hit", "stop_loss", "forced_exit", "reverse_signal", "manual", None] = None

    def is_expired(self, now: datetime | None = None) -> bool:
        check_time = now or utc_now()
        if self.exit_timestamp:
            return True
        # Not tracking original expiry in this type, caller should check
        return False
    
    def time_held_seconds(self, now: datetime | None = None) -> float:
        end_time = self.exit_timestamp or (now or utc_now())
        return (end_time - self.entry_timestamp).total_seconds()


@dataclass(slots=True)
class MomentumTradeRecord:
    """Persisted record of a completed momentum trade for backtesting/analysis."""
    trade_id: str
    market_id: str
    side: Literal["YES", "NO"]
    size: float
    entry_executable_price: float
    entry_target_price: float
    entry_stop_loss: float
    entry_timestamp: datetime
    seconds_to_expiry_at_entry: float
    spread_at_entry: float | None
    price_to_beat: float | None
    btc_spot_entry: float | None
    chainlink_ref_entry: float | None
    entry_reason: str
    
    exit_executable_price: float | None
    exit_timestamp: datetime | None
    exit_reason: Literal["target_hit", "stop_loss", "forced_exit", "reverse_signal", "manual", None]
    exit_seconds_to_expiry: float | None
    
    target_hit: bool
    stop_loss_hit: bool
    forced_exit: bool
    
    realized_pnl_usd: float | None
    fees_usd: float = 0.0
    
    # For evaluation
    reached_target_before_forced_exit: bool = False
    time_to_exit_sec: float | None = None
    

def to_utc_datetime(value: str | None) -> datetime | None:
    if not value:
        return None
    normalized = normalize_iso_datetime(value)
    return datetime.fromisoformat(normalized).astimezone(timezone.utc)


def normalize_iso_datetime(value: str) -> str:
    normalized = value.strip().replace("Z", "+00:00")
    match = re.search(r"\.(\d+)(?=([+-]\d{2}:\d{2})$)", normalized)
    if match is None:
        return normalized

    fractional = match.group(1)
    if len(fractional) >= 6:
        replacement = fractional[:6]
    else:
        replacement = fractional.ljust(6, "0")
    return normalized[: match.start(1)] + replacement + normalized[match.end(1) :]


def time_window_seconds(start: datetime | None, end: datetime | None) -> float | None:
    if start is None or end is None:
        return None
    return (end - start).total_seconds()


def expiry_from_seconds(seconds: int) -> datetime:
    return utc_now() + timedelta(seconds=seconds)
