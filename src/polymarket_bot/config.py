from __future__ import annotations

import os
from dataclasses import dataclass
from urllib.parse import urlparse
from typing import Iterable

from dotenv import load_dotenv

from .exceptions import ConfigurationError


def _parse_bool(value: str | None, default: bool) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _parse_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    return default if raw is None else float(raw)


def _parse_optional_float(name: str) -> float | None:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return None
    return float(raw)


def _parse_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    return default if raw is None else int(raw)


def _parse_csv(name: str, default: Iterable[str]) -> tuple[str, ...]:
    raw = os.getenv(name)
    if raw is None:
        return tuple(default)
    return tuple(part.strip().lower() for part in raw.split(",") if part.strip())


@dataclass(frozen=True)
class ApiSettings:
    gamma_api_url: str
    clob_api_url: str
    clob_ws_url: str
    spot_rest_url: str
    spot_ws_url: str
    spot_product_id: str
    timeout_seconds: float
    retry_attempts: int
    retry_backoff_seconds: float
    polymarket_base_url: str = "https://polymarket.com"


@dataclass(frozen=True)
class DiscoverySettings:
    page_limit: int
    max_pages: int
    asset_keywords: tuple[str, ...]
    window_keywords: tuple[str, ...]
    preferred_market_slug: str | None


@dataclass(frozen=True)
class StrategySettings:
    avoid_zone_low: float
    avoid_zone_high: float
    stretch_threshold: float
    extreme_stretch_threshold: float
    spot_move_threshold_bps: float
    spot_retrace_threshold_bps: float
    weakening_ratio: float
    min_impulse_dwell_seconds: float
    slowdown_body_ratio: float
    dangerous_continuation_bps: float
    expected_edge_buffer: float
    estimated_maker_fee_bps: float
    estimated_taker_fee_bps: float
    estimated_slippage_bps: float
    min_take_profit: float
    max_take_profit: float
    invalidation_buffer: float
    max_hold_seconds: int
    post_only_entries: bool
    entry_limit_price: float | None = None
    exit_limit_price: float | None = None
    trade_every_market: bool = False
    min_signal_confidence: float = 0.55


@dataclass(frozen=True)
class RiskSettings:
    bankroll_usd: float
    risk_per_trade_pct: float
    max_daily_loss_pct: float
    stop_after_consecutive_losses: int
    max_open_positions: int
    min_notional_usd: float
    max_notional_usd: float
    max_position_per_market: float = 250.0
    max_exposure_per_side_usd: float = 150.0


@dataclass(frozen=True)
class ExecutionSettings:
    trading_mode: str
    private_key: str | None
    funder: str | None
    signature_type: int
    api_key: str | None
    api_secret: str | None
    api_passphrase: str | None
    passive_order_type: str = "GTD"
    aggressive_order_type: str = "FAK"
    passive_order_ttl_seconds: int = 120
    stale_order_seconds: int = 8
    entry_stale_order_seconds: int = 20
    cancel_replace_cooldown_seconds: float = 1.5

    @property
    def is_live(self) -> bool:
        return self.trading_mode.lower() == "live"


@dataclass(frozen=True)
class LoggingSettings:
    level: str
    log_dir: str


@dataclass(frozen=True)
class GuardSettings:
    enable_geoblock_check: bool
    skip_infrastructure_checks: bool  # for paper mode testing only
    min_seconds_to_expiry: int
    max_spread: float
    min_top_book_depth: float
    max_top_book_imbalance: float
    max_slippage_bps: float
    max_midpoint_drift_bps: float
    max_book_staleness_seconds: float
    max_clock_skew_seconds: float
    max_ack_latency_ms: float
    max_cancel_latency_ms: float


@dataclass(frozen=True)
class MomentumStrategySettings:
    """Momentum/continuation strategy: enter <=0.85 executable, target >=0.95 executable."""
    enabled: bool
    entry_threshold: float  # legacy/display: equivalent to entry_range_max
    target_exit_threshold: float  # legacy/display: equivalent to target_exit_range_min
    stop_loss_threshold: float  # legacy/display: equivalent to stop_loss_range_max
    entry_range_min: float  # best ask must be >= this to enter
    entry_range_max: float  # best ask must be <= this to enter
    target_exit_range_min: float  # best bid >= this can trigger target exit
    target_exit_range_max: float  # best bid <= this is preferred target band
    stop_loss_range_min: float  # lower stop band boundary
    stop_loss_range_max: float  # upper stop band boundary
    max_spread: float
    min_entry_seconds_to_expiry: int
    forced_exit_seconds: int  # if open and <= this seconds remaining, exit
    post_exit_cooldown_sec: int  # wait before allowing new entry after exit
    post_loss_cooldown_sec: int  # wait before allowing new entry after loss
    max_position_usd: float  # max notional per position
    require_chainlink_alignment: bool  # if true, require alignment check to pass
    chainlink_alignment_max_diff_bps: int  # max allowed drift from oracle reference
    use_price_to_beat_filter: bool  # if true, filter by price_to_beat alignment
    price_to_beat_max_diff_bps: int  # max allowed drift from price_to_beat
    min_book_freshness_ms: int  # book must have updated within this many ms
    max_book_staleness_ms: int  # book must not be older than this
    min_depth_top3_usd: float  # minimum total liquidity in top 3 levels
    min_imbalance_for_entry: float  # minimum |bid_size - ask_size| / (bid + ask) for entry
    enable_event_level_backtest: bool  # allow backtesting on raw events
    ignore_spread: bool = False
    bypass_entry_restrictions: bool = False


@dataclass(frozen=True)
class ProbabilityStrategySettings:
    """Probability-based fair value strategy for BTC 5-minute markets.
    
    Uses:
    - z-score (chainlink vs price_to_beat) / remaining_vol
    - sigmoid to compute p_up/p_down from z, lead gap, drift, book imbalance
    - edge computation (fair value - executable price - fees - slippage)
    - dynamic exits when edge collapses, threshold weakens, or drift flips
    """
    enabled: bool
    mode: str  # "MAKER_EARLY" or "THRESHOLD_LATE"
    
    # Probability computation weights
    sigmoid_alpha: float  # weight on z-score
    sigmoid_beta: float  # weight on lead gap (bps)
    sigmoid_gamma: float  # weight on drift
    sigmoid_delta: float  # weight on book imbalance
    
    # Entry thresholds
    min_edge_bps: float  # minimum edge in bps after fees/slippage
    uncertainty_buffer_bps: float  # additional buffer for uncertainty
    min_z_abs_for_entry: float  # minimum |z| to consider entry
    min_probability: float  # minimum p_up or p_down (0.5+)
    
    # Execution rules
    max_spread_bps: float  # reject if spread > this
    min_top_depth_usd: float  # reject if top level < this notional
    max_book_staleness_ms: int  # reject if book older than this
    min_imbalance_abs: float  # min |imbalance| for entry
    
    # Timing rules
    final_seconds_no_entry: int  # no new entries in final N seconds
    early_window_maker_first_seconds: int  # in first N seconds, prefer maker
    max_hold_seconds: int  # max time to hold a position
    
    # Window/exposure tracking
    max_window_exposure_usd: float  # max notional per 5-min window
    max_consecutive_losses: int  # stop trading after N consecutive losses
    
    # Price feeds
    chainlink_timeout_seconds: int  # age tolerance for chainlink price
    binance_timeout_seconds: int  # age tolerance for binance price


@dataclass(frozen=True)
class BotSettings:
    api: ApiSettings
    discovery: DiscoverySettings
    strategy: StrategySettings
    risk: RiskSettings
    execution: ExecutionSettings
    logging: LoggingSettings
    guard: GuardSettings
    momentum_strategy: MomentumStrategySettings
    probability_strategy: ProbabilityStrategySettings
    loop_interval_seconds: float
    market_refresh_seconds: int


def load_settings() -> BotSettings:
    load_dotenv()

    api = ApiSettings(
        gamma_api_url=os.getenv("GAMMA_API_URL", "https://gamma-api.polymarket.com"),
        clob_api_url=os.getenv("CLOB_API_URL", "https://clob.polymarket.com"),
        clob_ws_url=os.getenv(
            "CLOB_WS_URL", "wss://ws-subscriptions-clob.polymarket.com/ws/market"
        ),
        polymarket_base_url=os.getenv("POLYMARKET_BASE_URL", "https://polymarket.com"),
        spot_rest_url=os.getenv("SPOT_REST_URL", "https://api.exchange.coinbase.com"),
        spot_ws_url=os.getenv("SPOT_WS_URL", "wss://ws-feed.exchange.coinbase.com"),
        spot_product_id=os.getenv("SPOT_PRODUCT_ID", "BTC-USD"),
        timeout_seconds=_parse_float("HTTP_TIMEOUT_SECONDS", 10.0),
        retry_attempts=_parse_int("HTTP_RETRY_ATTEMPTS", 4),
        retry_backoff_seconds=_parse_float("HTTP_RETRY_BACKOFF_SECONDS", 0.5),
    )

    discovery = DiscoverySettings(
        page_limit=_parse_int("DISCOVERY_PAGE_LIMIT", 200),
        max_pages=_parse_int("DISCOVERY_MAX_PAGES", 6),
        asset_keywords=_parse_csv("MARKET_KEYWORDS", ("bitcoin", "btc")),
        window_keywords=_parse_csv(
            "MARKET_WINDOW_KEYWORDS",
            ("5 min", "5 mins", "5 minute", "5 minutes", "next 5 minutes"),
        ),
        preferred_market_slug=_parse_market_slug(
            os.getenv("TARGET_MARKET_SLUG"),
            os.getenv("TARGET_MARKET_URL"),
        ),
    )

    strategy = StrategySettings(
        avoid_zone_low=_parse_float("AVOID_ZONE_LOW", 0.48),
        avoid_zone_high=_parse_float("AVOID_ZONE_HIGH", 0.52),
        stretch_threshold=_parse_float("STRETCH_THRESHOLD", 0.62),
        extreme_stretch_threshold=_parse_float("EXTREME_STRETCH_THRESHOLD", 0.70),
        spot_move_threshold_bps=_parse_float("SPOT_MOVE_THRESHOLD_BPS", 4.0),
        spot_retrace_threshold_bps=_parse_float("SPOT_RETRACE_THRESHOLD_BPS", 2.5),
        weakening_ratio=_parse_float("WEAKENING_RATIO", 0.35),
        min_impulse_dwell_seconds=_parse_float("MIN_IMPULSE_DWELL_SECONDS", 4.0),
        slowdown_body_ratio=_parse_float("SLOWDOWN_BODY_RATIO", 0.45),
        dangerous_continuation_bps=_parse_float("DANGEROUS_CONTINUATION_BPS", 2.0),
        expected_edge_buffer=_parse_float("EXPECTED_EDGE_BUFFER", 0.0025),
        estimated_maker_fee_bps=_parse_float("ESTIMATED_MAKER_FEE_BPS", 0.0),
        estimated_taker_fee_bps=_parse_float("ESTIMATED_TAKER_FEE_BPS", 0.0),
        estimated_slippage_bps=_parse_float("ESTIMATED_SLIPPAGE_BPS", 8.0),
        min_take_profit=_parse_float("MIN_TAKE_PROFIT", 0.03),
        max_take_profit=_parse_float("MAX_TAKE_PROFIT", 0.06),
        invalidation_buffer=_parse_float("INVALIDATION_BUFFER", 0.02),
        max_hold_seconds=_parse_int("MAX_HOLD_SECONDS", 40),
        post_only_entries=_parse_bool(os.getenv("POST_ONLY_ENTRIES"), True),
        entry_limit_price=_parse_optional_float("ENTRY_LIMIT_PRICE"),
        exit_limit_price=_parse_optional_float("EXIT_LIMIT_PRICE"),
        trade_every_market=_parse_bool(os.getenv("TRADE_EVERY_MARKET"), False),
        min_signal_confidence=_parse_float("MIN_SIGNAL_CONFIDENCE", 0.55),
    )

    risk = RiskSettings(
        bankroll_usd=_parse_float("BANKROLL_USD", 1000.0),
        risk_per_trade_pct=_parse_float("RISK_PER_TRADE_PCT", 0.0075),
        max_daily_loss_pct=_parse_float("MAX_DAILY_LOSS_PCT", 0.03),
        stop_after_consecutive_losses=_parse_int("STOP_AFTER_CONSECUTIVE_LOSSES", 3),
        max_open_positions=_parse_int("MAX_OPEN_POSITIONS", 1),
        min_notional_usd=_parse_float("MIN_NOTIONAL_USD", 5.0),
        max_notional_usd=_parse_float("MAX_NOTIONAL_USD", 50.0),
        max_position_per_market=_parse_float("MAX_POSITION_PER_MARKET", 250.0),
        max_exposure_per_side_usd=_parse_float("MAX_EXPOSURE_PER_SIDE_USD", 150.0),
    )

    execution = ExecutionSettings(
        trading_mode=os.getenv("POLY_TRADING_MODE", "paper").lower(),
        private_key=os.getenv("POLY_PRIVATE_KEY") or None,
        funder=os.getenv("POLY_FUNDER") or None,
        signature_type=_parse_int("POLY_SIGNATURE_TYPE", 2),
        api_key=os.getenv("POLY_API_KEY") or None,
        api_secret=os.getenv("POLY_API_SECRET") or None,
        api_passphrase=os.getenv("POLY_API_PASSPHRASE") or None,
        passive_order_type=_parse_order_type("PASSIVE_ORDER_TYPE", "GTD"),
        aggressive_order_type=_parse_order_type("AGGRESSIVE_ORDER_TYPE", "FAK"),
        passive_order_ttl_seconds=_parse_int("PASSIVE_ORDER_TTL_SECONDS", 120),
        stale_order_seconds=_parse_int("STALE_ORDER_SECONDS", 8),
        entry_stale_order_seconds=_parse_int("ENTRY_STALE_ORDER_SECONDS", 20),
        cancel_replace_cooldown_seconds=_parse_float("CANCEL_REPLACE_COOLDOWN_SECONDS", 1.5),
    )

    if execution.is_live and os.getenv("POLY_LIVE_CONFIRM", "").strip().upper() != "YES":
        raise ConfigurationError(
            "Refusing live trading without explicit confirmation. "
            "Set POLY_LIVE_CONFIRM=YES (and ensure you understand the risks)."
        )

    guard = GuardSettings(
        enable_geoblock_check=_parse_bool(os.getenv("ENABLE_GEOBLOCK_CHECK"), True),
        skip_infrastructure_checks=_parse_bool(os.getenv("SKIP_INFRASTRUCTURE_CHECKS"), False),
        min_seconds_to_expiry=_parse_int("MIN_SECONDS_TO_EXPIRY", 90),
        max_spread=_parse_float("MAX_SPREAD", 0.035),
        min_top_book_depth=_parse_float("MIN_TOP_BOOK_DEPTH", 25.0),
        max_top_book_imbalance=_parse_float("MAX_TOP_BOOK_IMBALANCE", 0.9),
        max_slippage_bps=_parse_float("MAX_SLIPPAGE_BPS", 20.0),
        max_midpoint_drift_bps=_parse_float("MAX_MIDPOINT_DRIFT_BPS", 20.0),
        max_book_staleness_seconds=_parse_float("MAX_BOOK_STALENESS_SECONDS", 5.0),
        max_clock_skew_seconds=_parse_float("MAX_CLOCK_SKEW_SECONDS", 5.0),
        max_ack_latency_ms=_parse_float("MAX_ACK_LATENCY_MS", 1500.0),
        max_cancel_latency_ms=_parse_float("MAX_CANCEL_LATENCY_MS", 1500.0),
    )

    momentum_strategy = MomentumStrategySettings(
        enabled=_parse_bool(os.getenv("STRATEGY_ENABLED"), True),
        entry_threshold=_parse_float("ENTRY_THRESHOLD", 0.85),
        target_exit_threshold=_parse_float("TARGET_EXIT_THRESHOLD", 0.95),
        stop_loss_threshold=_parse_float("STOP_LOSS_THRESHOLD", 0.78),
        entry_range_min=_parse_float("ENTRY_RANGE_MIN", _parse_float("ENTRY_THRESHOLD", 0.85)),
        entry_range_max=_parse_float("ENTRY_RANGE_MAX", _parse_float("ENTRY_THRESHOLD", 0.85)),
        target_exit_range_min=_parse_float("TARGET_EXIT_RANGE_MIN", _parse_float("TARGET_EXIT_THRESHOLD", 0.95)),
        target_exit_range_max=_parse_float("TARGET_EXIT_RANGE_MAX", _parse_float("TARGET_EXIT_THRESHOLD", 0.95)),
        stop_loss_range_min=_parse_float("STOP_LOSS_RANGE_MIN", _parse_float("STOP_LOSS_THRESHOLD", 0.78)),
        stop_loss_range_max=_parse_float("STOP_LOSS_RANGE_MAX", _parse_float("STOP_LOSS_THRESHOLD", 0.78)),
        max_spread=_parse_float("MOMENTUM_MAX_SPREAD", 0.03),
        min_entry_seconds_to_expiry=_parse_int("MIN_ENTRY_SECONDS_TO_EXPIRY", 75),
        forced_exit_seconds=_parse_int("FORCED_EXIT_SECONDS", 30),
        post_exit_cooldown_sec=_parse_int("POST_EXIT_COOLDOWN_SEC", 20),
        post_loss_cooldown_sec=_parse_int("POST_LOSS_COOLDOWN_SEC", 45),
        max_position_usd=_parse_float("MAX_POSITION_USD", 25.0),
        require_chainlink_alignment=_parse_bool(os.getenv("REQUIRE_CHAINLINK_ALIGNMENT"), True),
        chainlink_alignment_max_diff_bps=_parse_int("CHAINLINK_ALIGNMENT_MAX_DIFF_BPS", 20),
        use_price_to_beat_filter=_parse_bool(os.getenv("USE_PRICE_TO_BEAT_FILTER"), True),
        price_to_beat_max_diff_bps=_parse_int("PRICE_TO_BEAT_MAX_DIFF_BPS", 25),
        min_book_freshness_ms=_parse_int("MIN_BOOK_FRESHNESS_MS", 0),
        max_book_staleness_ms=_parse_int("MAX_BOOK_STALENESS_MS", 2500),
        min_depth_top3_usd=_parse_float("MIN_DEPTH_TOP3_USD", 50.0),
        min_imbalance_for_entry=_parse_float("MIN_IMBALANCE_FOR_ENTRY", 0.05),
        enable_event_level_backtest=_parse_bool(os.getenv("ENABLE_EVENT_LEVEL_BACKTEST"), True),
        ignore_spread=_parse_bool(os.getenv("MOMENTUM_IGNORE_SPREAD"), False),
        bypass_entry_restrictions=_parse_bool(os.getenv("MOMENTUM_BYPASS_ENTRY_RESTRICTIONS"), False),
    )

    if execution.is_live and (not execution.private_key or not execution.funder):
        raise ConfigurationError(
            "POLY_PRIVATE_KEY and POLY_FUNDER are required when POLY_TRADING_MODE=live"
        )

    if execution.passive_order_ttl_seconds <= 0:
        raise ConfigurationError("PASSIVE_ORDER_TTL_SECONDS must be greater than 0")

    if execution.stale_order_seconds <= 0:
        raise ConfigurationError("STALE_ORDER_SECONDS must be greater than 0")

    if execution.entry_stale_order_seconds < 0:
        raise ConfigurationError("ENTRY_STALE_ORDER_SECONDS must be greater than or equal to 0")

    if not (0.0 <= guard.max_top_book_imbalance <= 1.0):
        raise ConfigurationError("MAX_TOP_BOOK_IMBALANCE must be between 0 and 1")

    if strategy.entry_limit_price is not None and not (0.0 < strategy.entry_limit_price < 1.0):
        raise ConfigurationError("ENTRY_LIMIT_PRICE must be between 0 and 1")

    if strategy.exit_limit_price is not None and not (0.0 < strategy.exit_limit_price < 1.0):
        raise ConfigurationError("EXIT_LIMIT_PRICE must be between 0 and 1")

    if (
        strategy.entry_limit_price is not None
        and strategy.exit_limit_price is not None
        and strategy.exit_limit_price <= strategy.entry_limit_price
    ):
        raise ConfigurationError("EXIT_LIMIT_PRICE must be greater than ENTRY_LIMIT_PRICE")

    # Momentum strategy validation
    if momentum_strategy.entry_threshold <= 0.0 or momentum_strategy.entry_threshold >= 1.0:
        raise ConfigurationError("ENTRY_THRESHOLD must be between 0 and 1")
    if momentum_strategy.target_exit_threshold <= momentum_strategy.entry_threshold:
        raise ConfigurationError("TARGET_EXIT_THRESHOLD must be greater than ENTRY_THRESHOLD")
    if momentum_strategy.stop_loss_threshold >= momentum_strategy.entry_threshold:
        raise ConfigurationError("STOP_LOSS_THRESHOLD must be less than ENTRY_THRESHOLD")
    if not (0.0 < momentum_strategy.entry_range_min <= momentum_strategy.entry_range_max < 1.0):
        raise ConfigurationError("ENTRY_RANGE_MIN/ENTRY_RANGE_MAX must satisfy 0 < min <= max < 1")
    if not (0.0 < momentum_strategy.target_exit_range_min <= momentum_strategy.target_exit_range_max < 1.0):
        raise ConfigurationError("TARGET_EXIT_RANGE_MIN/TARGET_EXIT_RANGE_MAX must satisfy 0 < min <= max < 1")
    if not (0.0 < momentum_strategy.stop_loss_range_min <= momentum_strategy.stop_loss_range_max < 1.0):
        raise ConfigurationError("STOP_LOSS_RANGE_MIN/STOP_LOSS_RANGE_MAX must satisfy 0 < min <= max < 1")
    if momentum_strategy.target_exit_range_min <= momentum_strategy.entry_range_max:
        raise ConfigurationError("TARGET_EXIT_RANGE_MIN must be greater than ENTRY_RANGE_MAX")
    if momentum_strategy.stop_loss_range_max >= momentum_strategy.entry_range_min:
        raise ConfigurationError("STOP_LOSS_RANGE_MAX must be less than ENTRY_RANGE_MIN")
    if momentum_strategy.max_position_usd <= 0.0:
        raise ConfigurationError("MAX_POSITION_USD must be greater than 0")
    if momentum_strategy.min_entry_seconds_to_expiry < 0:
        raise ConfigurationError("MIN_ENTRY_SECONDS_TO_EXPIRY must be >= 0")
    if momentum_strategy.forced_exit_seconds < 0:
        raise ConfigurationError("FORCED_EXIT_SECONDS must be >= 0")

    probability_strategy = ProbabilityStrategySettings(
        enabled=_parse_bool(os.getenv("PROB_STRATEGY_ENABLED"), False),
        mode=os.getenv("PROB_STRATEGY_MODE", "THRESHOLD_LATE").upper(),
        sigmoid_alpha=_parse_float("PROB_SIGMOID_ALPHA", 0.3),
        sigmoid_beta=_parse_float("PROB_SIGMOID_BETA", 0.1),
        sigmoid_gamma=_parse_float("PROB_SIGMOID_GAMMA", 0.05),
        sigmoid_delta=_parse_float("PROB_SIGMOID_DELTA", 0.2),
        min_edge_bps=_parse_float("PROB_MIN_EDGE_BPS", 15.0),
        uncertainty_buffer_bps=_parse_float("PROB_UNCERTAINTY_BUFFER_BPS", 5.0),
        min_z_abs_for_entry=_parse_float("PROB_MIN_Z_ABS_FOR_ENTRY", 1.0),
        min_probability=_parse_float("PROB_MIN_PROBABILITY", 0.55),
        max_spread_bps=_parse_float("PROB_MAX_SPREAD_BPS", 30.0),
        min_top_depth_usd=_parse_float("PROB_MIN_TOP_DEPTH_USD", 25.0),
        max_book_staleness_ms=_parse_int("PROB_MAX_BOOK_STALENESS_MS", 2500),
        min_imbalance_abs=_parse_float("PROB_MIN_IMBALANCE_ABS", 0.05),
        final_seconds_no_entry=_parse_int("PROB_FINAL_SECONDS_NO_ENTRY", 8),
        early_window_maker_first_seconds=_parse_int("PROB_EARLY_WINDOW_MAKER_FIRST_SECONDS", 120),
        max_hold_seconds=_parse_int("PROB_MAX_HOLD_SECONDS", 240),
        max_window_exposure_usd=_parse_float("PROB_MAX_WINDOW_EXPOSURE_USD", 500.0),
        max_consecutive_losses=_parse_int("PROB_MAX_CONSECUTIVE_LOSSES", 3),
        chainlink_timeout_seconds=_parse_int("PROB_CHAINLINK_TIMEOUT_SECONDS", 60),
        binance_timeout_seconds=_parse_int("PROB_BINANCE_TIMEOUT_SECONDS", 10),
    )

    # Probability strategy validation
    if probability_strategy.mode not in {"MAKER_EARLY", "THRESHOLD_LATE"}:
        raise ConfigurationError("PROB_STRATEGY_MODE must be MAKER_EARLY or THRESHOLD_LATE")
    if probability_strategy.min_edge_bps < 0:
        raise ConfigurationError("PROB_MIN_EDGE_BPS must be >= 0")
    if not (0.5 <= probability_strategy.min_probability <= 1.0):
        raise ConfigurationError("PROB_MIN_PROBABILITY must be between 0.5 and 1.0")

    logging_settings = LoggingSettings(
        level=os.getenv("LOG_LEVEL", "INFO"),
        log_dir=os.getenv("LOG_DIR", "logs"),
    )

    loop_interval_seconds = _parse_float("BOT_LOOP_INTERVAL_SECONDS", 2.0)
    market_refresh_seconds = _parse_int("MARKET_REFRESH_SECONDS", 20)

    return BotSettings(
        api=api,
        discovery=discovery,
        strategy=strategy,
        risk=risk,
        execution=execution,
        logging=logging_settings,
        guard=guard,
        momentum_strategy=momentum_strategy,
        probability_strategy=probability_strategy,
        loop_interval_seconds=loop_interval_seconds,
        market_refresh_seconds=market_refresh_seconds,
    )


def _parse_market_slug(slug: str | None, url: str | None) -> str | None:
    if slug:
        return slug.strip()
    if not url:
        return None
    parsed = urlparse(url.strip())
    path = parsed.path.strip("/")
    if not path:
        return None
    parts = path.split("/")
    if len(parts) >= 2 and parts[0] == "event":
        return parts[1]
    return parts[-1] if parts else None


def _parse_order_type(name: str, default: str) -> str:
    raw = os.getenv(name, default).strip().upper()
    if raw not in {"GTC", "GTD", "FAK", "FOK"}:
        raise ConfigurationError(f"{name} must be one of GTC, GTD, FAK, FOK")
    return raw
