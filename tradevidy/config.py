"""Application configuration loaded from environment variables."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Tuple

DEFAULT_SYMBOLS: Tuple[str, ...] = (
    "BTC/USDT",
    "ETH/USDT",
    "SOL/USDT",
    "LINK/USDT",
    "AVAX/USDT",
)

DEFAULT_TIMEFRAME = "1h"
DEFAULT_CONSENSUS_MODE = "four_of_five"
IN_MEMORY_DB = ":memory:"


def _load_dotenv() -> None:
    """Load a local .env file when python-dotenv is installed."""
    try:
        from dotenv import load_dotenv
    except ImportError:
        return
    load_dotenv()


def _env(name: str, default: str = "") -> str:
    return os.getenv(name, default).strip()


def _env_int(name: str, default: int) -> int:
    raw = _env(name)
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def _env_bool(name: str, default: bool = False) -> bool:
    raw = _env(name).lower()
    if not raw:
        return default
    return raw in {"1", "true", "yes", "y", "on"}


def normalize_symbol(symbol: str) -> str:
    """Normalize BTCUSDT / BTC-USDT / btc/usdt to BTC/USDT."""
    value = symbol.strip().upper().replace("-", "/").replace("_", "/")
    if "/" not in value and value.endswith("USDT"):
        value = f"{value[:-4]}/USDT"
    return value


def parse_symbols(raw: str) -> Tuple[str, ...]:
    symbols = tuple(
        normalize_symbol(part)
        for part in raw.split(",")
        if part.strip()
    )
    return symbols or DEFAULT_SYMBOLS


def safe_platform_name(raw: str) -> str:
    """Keep platform labels short and safe for logs / Postgres text columns."""
    value = re.sub(r"[^a-zA-Z0-9_.-]+", "-", (raw or "").strip()).strip("-")
    return (value or "local")[:48]


@dataclass(frozen=True)
class Settings:
    """Runtime settings for the TradeVidy engine."""

    symbols: Tuple[str, ...] = DEFAULT_SYMBOLS
    timeframe: str = DEFAULT_TIMEFRAME
    warmup: int = 100
    history_limit: int = 500
    consensus_mode: str = DEFAULT_CONSENSUS_MODE
    performance_horizon: int = 4

    sqlite_path: Path = Path("data/tradevidy.db")
    binance_base_url: str = "https://api.binance.com"
    binance_fallback_url: str = "https://data-api.binance.vision"
    request_timeout: int = 20

    supabase_url: str = ""
    supabase_service_key: str = ""

    telegram_bot_token: str = ""
    telegram_chat_id: str = ""

    # Cloud / multi-platform coordination.
    cloud_mode: bool = False
    platform: str = "local"
    lock_ttl_seconds: int = 1800
    state_lookback_hours: int = 168

    dry_run: bool = False
    log_level: str = "INFO"

    @classmethod
    def from_env(cls) -> "Settings":
        _load_dotenv()

        timeframe = _env("TRADEVIDY_TIMEFRAME", DEFAULT_TIMEFRAME).lower()
        warmup = max(_env_int("TRADEVIDY_WARMUP", 100), 60)
        history_limit = max(_env_int("TRADEVIDY_HISTORY_LIMIT", 500), warmup + 50)

        cloud_mode = _env_bool("TRADEVIDY_CLOUD", False)
        default_db = IN_MEMORY_DB if cloud_mode else "data/tradevidy.db"
        db_raw = _env("TRADEVIDY_DB_PATH", default_db)
        consensus_mode = _env("TRADEVIDY_CONSENSUS_MODE", DEFAULT_CONSENSUS_MODE)

        return cls(
            symbols=parse_symbols(_env("TRADEVIDY_SYMBOLS", ",".join(DEFAULT_SYMBOLS))),
            timeframe=timeframe,
            warmup=warmup,
            history_limit=history_limit,
            consensus_mode=consensus_mode,
            performance_horizon=max(_env_int("TRADEVIDY_PERFORMANCE_HORIZON", 4), 1),
            sqlite_path=Path(db_raw),
            binance_base_url=_env("BINANCE_BASE_URL", "https://api.binance.com").rstrip("/"),
            binance_fallback_url=_env(
                "BINANCE_FALLBACK_URL", "https://data-api.binance.vision"
            ).rstrip("/"),
            request_timeout=max(_env_int("TRADEVIDY_REQUEST_TIMEOUT", 20), 5),
            supabase_url=_env("SUPABASE_URL").rstrip("/"),
            # Support both the legacy service_role name and the new secret key name.
            supabase_service_key=(
                _env("SUPABASE_SERVICE_ROLE_KEY") or _env("SUPABASE_SECRET_KEY")
            ),
            telegram_bot_token=_env("TELEGRAM_BOT_TOKEN"),
            telegram_chat_id=_env("TELEGRAM_CHAT_ID"),
            cloud_mode=cloud_mode,
            platform=safe_platform_name(
                _env("TRADEVIDY_PLATFORM", "local")
            ),
            lock_ttl_seconds=max(_env_int("TRADEVIDY_LOCK_TTL_SECONDS", 1800), 60),
            state_lookback_hours=max(
                _env_int("TRADEVIDY_STATE_LOOKBACK_HOURS", 168), 24
            ),
            dry_run=_env_bool("TRADEVIDY_DRY_RUN", False),
            log_level=_env("TRADEVIDY_LOG_LEVEL", "INFO").upper(),
        )

    @property
    def supabase_enabled(self) -> bool:
        return bool(self.supabase_url and self.supabase_service_key)

    @property
    def telegram_enabled(self) -> bool:
        return bool(self.telegram_bot_token and self.telegram_chat_id)

    @property
    def in_memory(self) -> bool:
        return str(self.sqlite_path) == IN_MEMORY_DB
