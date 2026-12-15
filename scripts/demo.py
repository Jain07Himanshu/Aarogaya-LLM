"""Repeatable 13-step Hackathon Live Demonstration Script for Aarogya LLM."""

from __future__ import annotations

import argparse
import os
import time

import requests
from dotenv import load_dotenv


def step(num: int, title: str) -> None:
    print(f"\n=== STEP {num}: {title} ===")


def main() -> None:
    load_dotenv()
    parser = argparse.ArgumentParser(description="Run Aarogya LLM live self-healing demo")
    parser.add_argument("--base-url", default="http://localhost:5000")
    parser.add_argument("--grafana-url", default="http://localhost:3000")
    parser.add_argument("--admin-token", default=os.getenv("ADMIN_TOKEN", "change-me-local-admin-token"))
    parser.add_argument("--slowdown-seconds", type=float, default=6.0)
    args = parser.parse_args()

    base = args.base_url.rstrip("/")
    headers = {"X-Admin-Token": args.admin_token}

    step(1, "Verify stack health")
    h = requests.get(f"{base}/api/health", timeout=10).json()
    print("Health:", h)

    step(2, "Send normal requests to primary model")
    for i in range(2):
        r = requests.post(
            f"{base}/api/chat",
            json={"prompt": f"Give a 1-sentence tip for monitoring AI latency (#{i+1})."},
            timeout=65,
        )
        print(f"Primary request {i+1}: status={r.status_code}", r.json())

    step(3, "Show live metrics summary & Grafana link")
    print("Metrics:", requests.get(f"{base}/api/metrics", timeout=10).json()["summary"])
    print(f"Open Grafana Dashboards: {args.grafana_url}/dashboards")

    step(4, f"Trigger controlled primary slowdown (+{args.slowdown_seconds}s)")
    inj = requests.post(
        f"{base}/api/admin/simulate-slowdown",
        headers=headers,
        json={"delay_seconds": args.slowdown_seconds, "target": "primary"},
        timeout=10,
    ).json()
    print("Fault injected:", inj)

    step(5, "Send requests during slowdown to trigger health degradation & alert")
    slow_trace_url = None
    for i in range(3):
        r = requests.post(
            f"{base}/api/chat",
            json={"prompt": f"Slowdown test prompt #{i+1}"},
            timeout=45,
        )
        data = r.json()
        slow_trace_url = data.get("tempo_trace_url")
        print(
            f"Slow request {i+1}: model={data.get('model')} latency={data.get('latency_ms')}ms "
            f"routing_state={data.get('routing_state')} simulated={data.get('simulated')}"
        )

    step(6, "Inspect backend health monitor & routing status")
    print(requests.get(f"{base}/api/routing/status", timeout=10).json())

    step(7, "Verify automatic switch to backup model")
    hist = requests.get(f"{base}/api/routing/history?limit=5", timeout=10).json()
    print("Recent routing history:", hist["items"])

    step(8, "Send user request served by backup model")
    bk = requests.post(
        f"{base}/api/chat",
        json={"prompt": "Confirm which model is currently serving requests."},
        timeout=65,
    ).json()
    print("Backup response:", {"model": bk.get("model"), "latency_ms": bk.get("latency_ms"), "routing_state": bk.get("routing_state")})

    step(9, "Investigate slow request trace in Grafana Tempo")
    print("Tempo trace URL:", slow_trace_url)

    step(10, "Remove injected slowdown")
    clr = requests.post(
        f"{base}/api/admin/reset",
        headers=headers,
        json={"reset_router": False},
        timeout=10,
    ).json()
    print("Fault cleared:", clr["fault_injection"])

    step(11, "Wait for cooldown and automatic recovery checks")
    while True:
        st = requests.get(f"{base}/api/routing/status", timeout=10).json()
        print(
            f"state={st['state']} cooldown={st['cooldown_remaining_seconds']}s "
            f"probes={st['recovery_successes']}/{st['recovery_target']}"
        )
        if st["state"] in ("PRIMARY_RESTORED", "PRIMARY_ACTIVE"):
            break
        time.sleep(5)

    step(12, "Verify automatic restoration of primary model")
    restored = requests.post(
        f"{base}/api/chat",
        json={"prompt": "Confirm primary model restoration."},
        timeout=65,
    ).json()
    print("Restored response:", {"model": restored.get("model"), "routing_state": restored.get("routing_state")})

    step(13, "Compare measured performance & estimated cost across both models")
    models_data = requests.get(f"{base}/api/models", timeout=10).json()
    print("Primary metrics:", models_data["primary"]["metrics"])
    print("Backup metrics:", models_data["backup"]["metrics"])


if __name__ == "__main__":
    main()
