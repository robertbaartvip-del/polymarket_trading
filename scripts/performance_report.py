from __future__ import annotations

import argparse
import json
import re
import statistics
from collections import Counter
from pathlib import Path


def _parse_closes_from_bot_log(path: Path) -> list[dict[str, object]]:
    if not path.exists():
        return []
    lines = path.read_text(encoding="utf-8", errors="ignore").splitlines()
    pat = re.compile(r"market_id=(\d+) side=(YES|NO) reason=([a-z_]+) pnl=([-0-9.]+)")
    rows: list[dict[str, object]] = []
    for line in lines:
        if "Position closed" not in line:
            continue
        m = pat.search(line)
        if not m:
            continue
        rows.append(
            {
                "market_id": m.group(1),
                "side": m.group(2),
                "reason": m.group(3),
                "pnl": float(m.group(4)),
                "raw": line,
            }
        )
    return rows


def _parse_entry_exit_counts_from_bot_log(path: Path) -> dict[str, int]:
    if not path.exists():
        return {"entry_posted": 0, "exit_posted": 0, "entry_failed": 0, "exit_failed": 0}
    text = path.read_text(encoding="utf-8", errors="ignore")
    return {
        "entry_posted": text.count("momentum ENTRY POSTED"),
        "exit_posted": text.count("momentum EXIT POSTED"),
        "entry_failed": text.count("momentum ENTRY POST FAILED"),
        "exit_failed": text.count("momentum EXIT POST FAILED"),
    }


def _try_parse_trade_journal(path: Path) -> dict[str, int]:
    if not path.exists():
        return {"signals": 0, "snapshots": 0, "orders": 0, "closes": 0}
    signals = snapshots = orders = closes = 0
    for line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        if not line.strip():
            continue
        try:
            obj = json.loads(line)
        except Exception:
            continue
        event = str(obj.get("event") or "")
        if event == "signal":
            signals += 1
        elif event == "snapshot":
            snapshots += 1
        elif event in {"order", "cancel"}:
            orders += 1
        elif event == "close":
            closes += 1
    return {"signals": signals, "snapshots": snapshots, "orders": orders, "closes": closes}


def main() -> int:
    parser = argparse.ArgumentParser(description="Summarize bot performance from logs/")
    parser.add_argument("--log", default="logs/bot.log", help="Path to bot.log")
    parser.add_argument("--journal", default="logs/trade_journal.jsonl", help="Path to trade journal jsonl")
    args = parser.parse_args()

    log_path = Path(args.log)
    journal_path = Path(args.journal)

    closes = _parse_closes_from_bot_log(log_path)
    counts = _parse_entry_exit_counts_from_bot_log(log_path)
    journal_counts = _try_parse_trade_journal(journal_path)

    print(f"log={log_path} exists={log_path.exists()}")
    print(f"journal={journal_path} exists={journal_path.exists()}")
    print("")
    print("## Activity")
    for k, v in counts.items():
        print(f"{k}: {v}")
    for k, v in journal_counts.items():
        print(f"journal_{k}: {v}")

    print("")
    print("## Closed trades (from bot.log)")
    print(f"count: {len(closes)}")
    if not closes:
        return 0

    pnls = [float(c["pnl"]) for c in closes]
    reasons = Counter(str(c["reason"]) for c in closes)
    markets = Counter(str(c["market_id"]) for c in closes)

    print(f"markets_traded: {len(markets)}")
    print(f"reasons: {dict(reasons)}")
    print(f"total_pnl: {sum(pnls):.2f}")
    print(f"avg_pnl: {statistics.mean(pnls):.3f}")
    print(f"median_pnl: {statistics.median(pnls):.3f}")
    print(f"min_pnl: {min(pnls):.3f}")
    print(f"max_pnl: {max(pnls):.3f}")
    print(f"top_markets: {markets.most_common(10)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

