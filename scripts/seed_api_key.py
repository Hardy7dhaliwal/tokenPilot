"""Create a TokenPilot API key and persist it to Postgres.

Usage:
    python scripts/seed_api_key.py --name "dev-key" [--email alice@co]

Outputs the raw key to stdout — the raw key is shown **exactly once**;
later runs reproduce only the public fields (id, prefix, name).
"""
from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

# Make ``app`` importable when running from the repo root.
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "gateway"))

from sqlalchemy import select  # noqa: E402

from app.core.config import get_settings  # noqa: E402
from app.core.security import generate_api_key  # noqa: E402
from app.db.models import APIKey  # noqa: E402
from app.db.session import async_session_factory  # noqa: E402


async def create_key(name: str, email: str | None) -> None:
    raw, hsh, prefix = generate_api_key()
    settings = get_settings()
    async with async_session_factory() as session:
        row = APIKey(
            key_hash=hsh, key_prefix=prefix, name=name, owner_email=email, is_active=True
        )
        session.add(row)
        await session.commit()
        key_id = row.id
    print(f"API key created.")
    print(f"  id        : {key_id}")
    print(f"  name      : {name}")
    print(f"  prefix    : {prefix}")
    print(f"  raw key   : {raw}")
    print()
    print("Store the raw key now — it is the only time it will be shown.")
    print("Set it in your env as TP_KEY or TOKENPILOT_API_KEY.")


def main() -> None:
    parser = argparse.ArgumentParser(description="Mint a TokenPilot API key.")
    parser.add_argument("--name", required=True, help="Human-friendly label")
    parser.add_argument("--email", default=None, help="Optional owner email")
    args = parser.parse_args()
    asyncio.run(create_key(args.name, args.email))


if __name__ == "__main__":
    main()
