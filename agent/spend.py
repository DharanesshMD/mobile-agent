"""Muse API spend ledger: one JSON line per paid call (model, kind, bot and job, tokens, estimated USD) in the file MUSE_SPEND_LOG names.

The server turns it on (data/spend.jsonl); with the variable unset nothing is written, so tests and one-off scripts leave no trace.
Prices are the list prices in docs/models.md (USD, standard mode). `python -m agent.spend [file] [--since ISO]` prints the totals.
"""
import json
import os
import sys
import threading
import time
from collections import defaultdict

from agent import logs

PER_M = {  # USD per 1M tokens: (cached input, uncached input, output)
    "muse-wonder-1.0": (0.20, 4.00, 20.00),
    "muse-spark-1.3": (0.15, 1.25, 4.25), "muse-spark-1.2": (0.15, 1.25, 4.25), "muse-spark-1.1": (0.15, 1.25, 4.25),
    "muse-spark-1.3-contributor": (0.002, 0.10, 0.20), "muse-spark-1.2-contributor": (0.002, 0.10, 0.20),
}
SEARCH_USD = 2.50 / 1000
IMAGE_USD = 0.01
TRANSCRIBE_USD_PER_S = 0.18 / 3600

_lock = threading.Lock()


def token_cost(model: str, usage: dict) -> tuple[int, int, int, float]:
    """(input, cached, output, usd) for one response's `usage` block; an unknown model is priced as Wonder, the dearest."""
    inp = usage.get("prompt_tokens", usage.get("input_tokens", 0)) or 0
    out = usage.get("completion_tokens", usage.get("output_tokens", 0)) or 0
    details = usage.get("prompt_tokens_details") or usage.get("input_tokens_details") or {}
    cached = min(details.get("cached_tokens", 0) or 0, inp)
    c, i, o = PER_M.get(model, PER_M["muse-wonder-1.0"])
    return inp, cached, out, (cached * c + (inp - cached) * i + out * o) / 1e6


def record(model: str, kind: str, usd: float, **fields) -> None:
    path = os.environ.get("MUSE_SPEND_LOG")
    if not path:
        return
    who = {k: v for k, v in logs.context().items() if k in ("bot", "job")}  # whose turn or phone task the call was for
    line = json.dumps({"t": time.strftime("%Y-%m-%dT%H:%M:%S"), "model": model, "kind": kind, "usd": round(usd, 6), **who, **fields})
    try:
        with _lock, open(path, "a") as f:
            f.write(line + "\n")
    except OSError:  # a ledger that cannot be written must never stop the agent
        pass


def summary(path: str, since: str = "") -> str:
    rows = []
    try:
        with open(path) as f:
            rows = [r for r in map(json.loads, filter(str.strip, f)) if r.get("t", "") >= since]
    except FileNotFoundError:
        pass
    by = defaultdict(lambda: {"calls": 0, "in": 0, "cached": 0, "out": 0, "usd": 0.0})
    for r in rows:
        b = by[(r["model"], r["kind"])]
        b["calls"] += 1
        b["usd"] += r["usd"]
        for k in ("in", "cached", "out"):
            b[k] += r.get(k, 0)
    lines = [f"{'model':<28}{'kind':<12}{'calls':>7}{'input':>11}{'cached':>10}{'output':>9}{'USD':>10}"]
    for (m, k), b in sorted(by.items()):
        lines.append(f"{m:<28}{k:<12}{b['calls']:>7}{b['in']:>11,}{b['cached']:>10,}{b['out']:>9,}{b['usd']:>10.4f}")
    lines.append(f"{'total':<40}{sum(b['calls'] for b in by.values()):>7}{'':>30}{sum(b['usd'] for b in by.values()):>10.4f}")
    if rows:
        lines.append(f"from {rows[0]['t']} to {rows[-1]['t']}")
    return "\n".join(lines)


if __name__ == "__main__":
    args = sys.argv[1:]
    since = args[args.index("--since") + 1] if "--since" in args else ""
    files = [a for a in args if not a.startswith("--") and a != since]
    print(summary(files[0] if files else os.environ.get("MUSE_SPEND_LOG", "data/spend.jsonl"), since))
