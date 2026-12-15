"""Reset fault injections and optionally reset ModelRouter state."""

from __future__ import annotations

import argparse
import os

import requests
from dotenv import load_dotenv


def main() -> None:
    load_dotenv()
    parser = argparse.ArgumentParser(description="Reset Aarogya LLM demo state")
    parser.add_argument("--base-url", default="http://localhost:5000")
    parser.add_argument("--admin-token", default=os.getenv("ADMIN_TOKEN", "change-me-local-admin-token"))
    parser.add_argument("--reset-router", action="store_true", default=True)
    args = parser.parse_args()

    resp = requests.post(
        f"{args.base_url.rstrip('/')}/api/admin/reset",
        headers={"X-Admin-Token": args.admin_token},
        json={"reset_router": args.reset_router},
        timeout=10,
    )
    resp.raise_for_status()
    print("Demo state reset:", resp.json())


if __name__ == "__main__":
    main()
