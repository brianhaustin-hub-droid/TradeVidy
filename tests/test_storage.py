import tempfile
import unittest
from pathlib import Path

from tradevidy.models import AlertRecord, Candle, Signal, make_alert_id
from tradevidy.storage import Storage


class StorageTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.storage = Storage(Path(self.tmp.name) / "test.db")

    def tearDown(self) -> None:
        self.storage.close()
        self.tmp.cleanup()

    def test_candles_and_checkpoint(self) -> None:
        candle = Candle(
            symbol="BTC/USDT",
            timeframe="1h",
            timestamp=1_700_000_000_000,
            open=100.0,
            high=110.0,
            low=90.0,
            close=105.0,
            volume=12.5,
        )
        self.assertEqual(self.storage.upsert_candles([candle]), 1)
        rows = self.storage.get_recent_candles("BTC/USDT", "1h", 10)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["close"], 105.0)

        self.assertIsNone(self.storage.get_checkpoint("BTC/USDT", "1h"))
        self.storage.set_checkpoint("BTC/USDT", "1h", candle.timestamp)
        self.assertEqual(
            self.storage.get_checkpoint("BTC/USDT", "1h"), candle.timestamp
        )

    def test_signal_idempotency_and_alert_dedupe(self) -> None:
        signal = Signal.create(
            symbol="BTC/USDT",
            timeframe="1h",
            candle_ts=1_700_000_000_000,
            close=105.0,
            score=4,
            signal="LONG",
            votes={"rsi": 1, "stochrsi": 1, "macd": 1, "bollinger": 1, "obv": 0},
            consensus_mode="four_of_five",
        )
        self.assertTrue(self.storage.save_signal(signal))
        self.assertFalse(self.storage.save_signal(signal))
        self.assertTrue(self.storage.signal_exists(signal.id))

        self.assertFalse(self.storage.alert_exists(signal.id, "telegram"))
        alert = AlertRecord(
            id=make_alert_id(signal.id, "telegram"),
            signal_id=signal.id,
            channel="telegram",
            status="sent",
        )
        self.storage.save_alert(alert)
        self.assertTrue(self.storage.alert_exists(signal.id, "telegram"))

        pending = self.storage.get_unscored_signals()
        self.assertEqual(len(pending), 1)
        self.assertEqual(pending[0]["signal"], "LONG")

    def test_counts(self) -> None:
        self.assertEqual(
            self.storage.counts(),
            {"candles": 0, "signals": 0, "alerts": 0, "performance": 0, "markets": 0},
        )


if __name__ == "__main__":
    unittest.main()
