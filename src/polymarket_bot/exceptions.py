class BotError(Exception):
    """Base exception for bot-specific errors."""


class ConfigurationError(BotError):
    """Raised when required configuration is missing or invalid."""


class ApiError(BotError):
    """Raised when a remote API call fails after retries."""


class DiscoveryError(BotError):
    """Raised when market discovery cannot resolve a tradable market."""


class ExecutionError(BotError):
    """Raised when order placement or cancellation fails."""


class RiskLimitError(BotError):
    """Raised when the bot should not trade because risk limits are hit."""
