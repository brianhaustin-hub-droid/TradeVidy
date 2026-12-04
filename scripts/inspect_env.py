"""Inspect .env variable names without printing secret values.

Usage:
    python scripts/inspect_env.py
"""

from __future__ import annotations

from pathlib import Path

from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[1]
ENV_PATH = ROOT / ".env"


def describe(value: str) -> str:
    if not value:
        return "EMPTY"
    if value.startswith("sb_secret_"):
        return f"len={len(value)} type=secret (server-side)"
    if value.startswith("sb_publishable_"):
        return f"len={len(value)} type=publishable (browser)"
    if value.startswith("eyJ"):
        return f"len={len(value)} type=legacy JWT"
    if value.startswith("http"):
        return value
    return f"len={len(value)}"


def main() -> int:
    if not ENV_PATH.exists():
        print(f".env not found at {ENV_PATH}")
        return 1

    values = dotenv_values(ENV_PATH)
    print(f"Inspecting {ENV_PATH}\n")
    for key in sorted(values):
        value = values[key] or ""
        if key.startswith("SUPABASE") or key.startswith("TELEGRAM"):
            print(f"{key}: {describe(value)}")
        else:
            print(f"{key}: {'set' if value else 'EMPTY'}")
    print("\nExpected Supabase variable names:")
    print("  SUPABASE_URL")
    print("  SUPABASE_SERVICE_ROLE_KEY")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
