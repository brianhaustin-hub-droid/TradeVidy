"""Tests for cloud coordination, in-memory storage, and settings."""

from __future__ import annotations

import os
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from tradevidy.config import IN_MEMORY_DB, Settings, safe_platform_name
from tradevidy.storage import Storage
from tradevidy.supabase_sync import SupabaseSync

ROOT = Path(__file__).resolve().parents[1]


class FakeResponse:
    def __init__(self, status_code: int = 200, payload=None, text: str = "") -> None:
        self.status_code = status_code
        self._payload = payload
        self.text = text
        self.content = b"x" if payload is not None else b""

    def json(self):
        return self._payload


class SettingsCloudTests(unittest.TestCase):
    def test_cloud_mode_defaults_to_memory(self) -> None:
        env = {"TRADEVIDY_CLOUD": "true"}
        with patch.dict(os.environ, env, clear=True), patch(
            "tradevidy.config._load_dotenv", lambda: None
        ):
            settings = Settings.from_env()
        self.assertTrue(settings.cloud_mode)
        self.assertTrue(settings.in_memory)
        self.assertEqual(str(settings.sqlite_path), IN_MEMORY_DB)

    def test_local_mode_keeps_file_db(self) -> None:
        with patch.dict(os.environ, {}, clear=True), patch(
            "tradevidy.config._load_dotenv", lambda: None
        ):
            settings = Settings.from_env()
        self.assertFalse(settings.cloud_mode)
        self.assertFalse(settings.in_memory)

    def test_platform_name_is_sanitized(self) -> None:
        self.assertEqual(safe_platform_name("github primary!!"), "github-primary")
        self.assertEqual(safe_platform_name(""), "local")
        self.assertEqual(safe_platform_name("///"), "local")


class MemoryStorageTests(unittest.TestCase):
    def test_memory_storage_round_trip(self) -> None:
        storage = Storage(Path(":memory:"))
        try:
            storage.set_checkpoint("BTC/USDT", "1h", 123)
            self.assertEqual(storage.get_checkpoint("BTC/USDT", "1h"), 123)
            self.assertEqual(storage.counts()["signals"], 0)
        finally:
            storage.close()


class SupabaseCloudTests(unittest.TestCase):
    def make_sync(self) -> SupabaseSync:
        return SupabaseSync(url="https://example.supabase.co", service_key="k")

    def test_claim_lock_calls_rpc(self) -> None:
        sync = self.make_sync()
        with patch(
            "tradevidy.supabase_sync.requests.post",
            return_value=FakeResponse(200, True),
        ) as post:
            self.assertTrue(sync.claim_lock("owner-1", "github-primary", 900))
        args, kwargs = post.call_args
        self.assertTrue(args[0].endswith("/rest/v1/rpc/claim_engine_lock"))
        self.assertEqual(kwargs["json"]["p_owner"], "owner-1")
        self.assertEqual(kwargs["json"]["p_platform"], "github-primary")
        self.assertEqual(kwargs["json"]["p_ttl_seconds"], 900)

    def test_claim_lock_false_when_rpc_returns_false(self) -> None:
        sync = self.make_sync()
        with patch(
            "tradevidy.supabase_sync.requests.post",
            return_value=FakeResponse(200, False),
        ):
            self.assertFalse(sync.claim_lock("owner-1", "github-primary"))

    def test_pull_state_hydrates_checkpoints_signals_alerts(self) -> None:
        sync = self.make_sync()
        storage = Storage(Path(":memory:"))

        def fake_get(table, params):  # noqa: ANN001
            if table == "engine_checkpoints":
                return [{"symbol": "BTC/USDT", "timeframe": "1h", "last_ts": 111}]
            if table == "signals":
                return [
                    {
                        "id": "sig-1",
                        "symbol": "BTC/USDT",
                        "timeframe": "1h",
                        "candle_ts": 111,
                        "close": 100.0,
                        "score": -4,
                        "signal": "SHORT",
                        "votes": {"rsi": -1, "macd": -1},
                        "consensus_mode": "four_of_five",
                        "created_at": "2026-12-04T18:00:00+00:00",
                    }
                ]
            if table == "alerts":
                return [
                    {
                        "id": "alert-1",
                        "signal_id": "sig-1",
                        "channel": "telegram",
                        "status": "sent",
                        "error": None,
                        "sent_at": "2026-12-04T18:01:00+00:00",
                        "created_at": "2026-12-04T18:01:00+00:00",
                    }
                ]
            return None

        try:
            with patch.object(sync, "_get", side_effect=fake_get):
                self.assertTrue(sync.pull_state(storage, lookback_hours=24))
            self.assertEqual(storage.get_checkpoint("BTC/USDT", "1h"), 111)
            self.assertTrue(storage.alert_exists("sig-1", "telegram"))
            self.assertEqual(storage.counts()["signals"], 1)
            self.assertEqual(storage.counts()["alerts"], 1)
        finally:
            storage.close()

    def test_pull_state_aborts_when_read_fails(self) -> None:
        sync = self.make_sync()
        storage = Storage(Path(":memory:"))
        try:
            with patch.object(sync, "_get", return_value=None):
                self.assertFalse(sync.pull_state(storage))
        finally:
            storage.close()

    def test_cloud_health_false_without_tables(self) -> None:
        sync = self.make_sync()
        with patch.object(sync, "_get", return_value=None):
            self.assertFalse(sync.cloud_health_check())


class EngineCloudGuardTests(unittest.TestCase):
    def test_cloud_engine_skips_when_lock_held(self) -> None:
        from tradevidy.engine import Engine

        settings = Settings(
            cloud_mode=True,
            platform="test",
            sqlite_path=Path(":memory:"),
            supabase_url="https://example.supabase.co",
            supabase_service_key="k",
        )
        with patch("tradevidy.engine.log_supabase_status", lambda sync: None), patch.object(
            SupabaseSync, "cloud_health_check", return_value=True
        ), patch.object(SupabaseSync, "claim_lock", return_value=False), patch.object(
            Engine, "_run_cycle", MagicMock(return_value=[])
        ) as cycle:
            engine = Engine(settings)
            try:
                self.assertEqual(engine.run_once(), [])
                cycle.assert_not_called()
            finally:
                engine.close()


class IntegrationAssetTests(unittest.TestCase):
    def test_cloud_sql_has_core_functions(self) -> None:
        sql = (ROOT / "sql" / "002_cloud.sql").read_text(encoding="utf-8")
        for name in (
            "claim_engine_lock",
            "finish_engine_run",
            "claim_dispatch",
            "release_dispatch",
            "get_engine_health",
        ):
            self.assertIn(name, sql)

    def test_workflows_use_cloud_mode(self) -> None:
        for name in ("engine.yml", "engine-backup.yml", "watchdog.yml"):
            text = (ROOT / ".github" / "workflows" / name).read_text(encoding="utf-8")
            self.assertIn("TRADEVIDY_CLOUD", text)
            self.assertIn("SUPABASE_SECRET_KEY", text)


if __name__ == "__main__":
    unittest.main()
