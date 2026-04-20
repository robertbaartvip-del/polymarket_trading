from __future__ import annotations

import json
import logging
from dataclasses import asdict, is_dataclass
from datetime import datetime
from pathlib import Path
from threading import Lock
from typing import Any


def configure_logging(log_dir: str, level: str) -> logging.Logger:
    path = Path(log_dir)
    path.mkdir(parents=True, exist_ok=True)

    logger = logging.getLogger("polymarket_bot")
    logger.setLevel(level.upper())
    logger.handlers.clear()

    formatter = logging.Formatter(
        fmt="%(asctime)s %(levelname)s %(name)s %(message)s",
        datefmt="%Y-%m-%dT%H:%M:%S%z",
    )

    console_handler = logging.StreamHandler()
    console_handler.setFormatter(formatter)
    logger.addHandler(console_handler)

    file_handler = logging.FileHandler(path / "bot.log", encoding="utf-8")
    file_handler.setFormatter(formatter)
    logger.addHandler(file_handler)
    logger.propagate = False
    return logger


class TradeJournal:
    def __init__(self, log_dir: str) -> None:
        base = Path(log_dir)
        base.mkdir(parents=True, exist_ok=True)
        self._path = base / "trade_journal.jsonl"
        self._lock = Lock()

    def write(self, event_type: str, payload: dict[str, Any]) -> None:
        record = {
            "event_type": event_type,
            "timestamp": datetime.utcnow().isoformat() + "Z",
            **payload,
        }
        with self._lock:
            with self._path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(record, default=_json_default) + "\n")

    def log_signal(self, payload: Any) -> None:
        self.write("signal", _serialize(payload))

    def log_skip(self, payload: Any) -> None:
        self.write("skip", _serialize(payload))

    def log_order(self, payload: Any) -> None:
        self.write("order", _serialize(payload))

    def log_fill(self, payload: Any) -> None:
        self.write("fill", _serialize(payload))

    def log_close(self, payload: Any) -> None:
        self.write("close", _serialize(payload))

    def log_snapshot(self, payload: Any) -> None:
        self.write("snapshot", _serialize(payload))

    def replay(self) -> list[dict[str, Any]]:
        if not self._path.exists():
            return []
        with self._path.open("r", encoding="utf-8") as handle:
            return [json.loads(line) for line in handle if line.strip()]


def _serialize(payload: Any) -> dict[str, Any]:
    if is_dataclass(payload):
        return asdict(payload)
    if isinstance(payload, dict):
        return payload
    return {"value": str(payload)}


def _json_default(value: Any) -> Any:
    if is_dataclass(value):
        return asdict(value)
    if isinstance(value, datetime):
        return value.isoformat()
    return str(value)
