"""Concurrent HTTP load generator for Aarogya LLM."""

from __future__ import annotations

import argparse
import statistics
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any

import requests

PROMPTS = [
    "Summarize why p95 latency matters for clinical AI assistants in two lines.",
    "List three telemetry signals critical for LLM observability.",
    "Explain circuit-breaker cooldowns for model fallback concisely.",
    "What is the difference between input tokens and output tokens?",
]


def send_one(base_url: str, idx: int, timeout: float) -> dict[str, Any]:
    prompt = PROMPTS[idx % len(PROMPTS)]
    start = time.perf_counter()
    try:
        resp = requests.post(
            f"{base_url.rstrip('/')}/api/chat",
            json={"prompt": prompt},
            timeout=timeout,
        )
        elapsed_ms = (time.perf_counter() - start) * 1000.0
        data = resp.json() if resp.headers.get("content-type", "").startswith("application/json") else {}
        return {
            "status_code": resp.status_code,
            "ok": resp.status_code == 200,
            "elapsed_ms": elapsed_ms,
            "model": data.get("model", "unknown"),
            "routing_state": data.get("routing_state", "unknown"),
            "simulated": data.get("simulated", False),
        }
    except Exception as exc:
        return {
            "status_code": 0,
            "ok": False,
            "elapsed_ms": (time.perf_counter() - start) * 1000.0,
            "error": str(exc),
        }


def main() -> None:
    parser = argparse.ArgumentParser(description="Load test Aarogya LLM /api/chat")
    parser.add_argument("--base-url", default="http://localhost:5000")
    parser.add_argument("--requests", type=int, default=12)
    parser.add_argument("--concurrency", type=int, default=4)
    parser.add_argument("--timeout", type=float, default=35.0)
    args = parser.parse_args()

    results: list[dict[str, Any]] = []
    t0 = time.perf_counter()
    with ThreadPoolExecutor(max_workers=args.concurrency) as pool:
        futures = [
            pool.submit(send_one, args.base_url, i, args.timeout)
            for i in range(args.requests)
        ]
        for fut in as_completed(futures):
            results.append(fut.result())
    wall_s = time.perf_counter() - t0

    latencies = sorted(r["elapsed_ms"] for r in results)
    ok_count = sum(1 for r in results if r["ok"])
    p95 = latencies[min(len(latencies) - 1, int(0.95 * (len(latencies) - 1)))] if latencies else 0.0

    print(f"Completed {len(results)} requests in {wall_s:.2f}s (concurrency={args.concurrency})")
    print(f"Success: {ok_count}/{len(results)} | Failures: {len(results) - ok_count}")
    if latencies:
        print(
            f"Client Latency ms -> min={min(latencies):.1f}, avg={statistics.mean(latencies):.1f}, "
            f"p95={p95:.1f}, max={max(latencies):.1f}"
        )
    by_model: dict[str, int] = {}
    for r in results:
        m = str(r.get("model", "error"))
        by_model[m] = by_model.get(m, 0) + 1
    print(f"Model distribution: {by_model}")


if __name__ == "__main__":
    main()
