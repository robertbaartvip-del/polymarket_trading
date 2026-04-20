"""Polymarket BTC 5-minute trading bot."""

import asyncio
import sys

# Windows asyncio fix: prefer Selector loop for cleaner shutdown with websockets/aiohttp.
if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

__all__ = ["__version__"]

__version__ = "0.1.0"
