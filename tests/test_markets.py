"""Tests for dynamic market discovery, filtering, migration and fallbacks."""

from __future__ import annotations

import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from tradevidy.data import (
    DataError,
    _equivalent,
    _fetch_bitget,
    _fetch_bybit,
    _fetch_htx,
    _fetch_kucoin,
    _fetch_kraken,
    _fetch_mexc,
    fetch_market_ohlcv,
)
from tradevidy.engine import candle_is_fresh, checkpoint_key, legacy_market
from tradevidy.markets import (
    Market,
    MarketFilters,
    MarketRegistry,
    discover_binance_spot,
    discover_bitget_spot,
    discover_bybit_spot,
    discover_coinbase_spot,
    discover_kucoin_spot,
    discover_kraken_spot,
    discover_mexc_spot,
    discover_okx_spot,
    is_leveraged,
    select_eligible,
)
from tradevidy.models import make_signal_id
from tradevidy.storage import Storage


class FakeResponse:
    def __init__(self, payload, status_code: int = 200) -> None:
        self._payload = payload
        self.status_code = status_code

    def json(self):
        return self._payload

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


class MarketIdentityTests(unittest.TestCase):
    def test_display_symbol_is_not_identity(self) -> None:
        binance = Market("binance", "spot", "BTCUSDT", "BTC", "USDT")
        okx = Market("okx", "spot", "BTC-USDT", "BTC", "USDT")
        self.assertEqual(binance.symbol, okx.symbol)
        self.assertNotEqual(binance.id, okx.id)

    def test_equivalent_requires_same_quote(self) -> None:
        binance = Market("binance", "spot", "BTCUSDT", "BTC", "USDT")
        okx = Market("okx", "spot", "BTC-USDT", "BTC", "USDT")
        coinbase_usd = Market("coinbase", "spot", "BTC-USD", "BTC", "USD")
        self.assertTrue(_equivalent(binance, okx))
        self.assertFalse(_equivalent(binance, coinbase_usd))

    def test_signal_id_is_backward_compatible_and_exchange_safe(self) -> None:
        import hashlib

        legacy = hashlib.sha256(
            b"BTC/USDT|1h|123|four_of_five"
        ).hexdigest()[:32]
        self.assertEqual(
            make_signal_id("BTC/USDT", "1h", 123, "four_of_five"), legacy
        )
        self.assertEqual(
            make_signal_id(
                "BTC/USDT", "1h", 123, "four_of_five",
                exchange="binance", instrument_id="BTCUSDT",
            ),
            legacy,
        )
        self.assertNotEqual(
            make_signal_id(
                "BTC/USDT", "1h", 123, "four_of_five",
                exchange="okx", instrument_id="BTC-USDT",
            ),
            legacy,
        )

    def test_checkpoint_key_keeps_binance_legacy(self) -> None:
        self.assertEqual(checkpoint_key(legacy_market("BTC/USDT")), "BTC/USDT")
        okx = Market("okx", "spot", "BTC-USDT", "BTC", "USDT")
        self.assertEqual(checkpoint_key(okx), "okx:spot:BTC-USDT")

    def test_market_round_trips_through_a_row(self) -> None:
        market = Market(
            "okx", "spot", "BTC-USDT", "BTC", "USDT",
            last_price=50000, quote_volume_24h=9_000_000, is_eligible=True,
        )
        rebuilt = Market.from_row(market.to_row())
        self.assertEqual(rebuilt.id, market.id)
        self.assertEqual(rebuilt.symbol, "BTC/USDT")
        self.assertTrue(rebuilt.is_eligible)


class FilterTests(unittest.TestCase):
    def test_filters_volume_spread_and_leveraged(self) -> None:
        filters = MarketFilters(min_quote_volume_24h=1_000_000, max_spread_bps=50)
        good = Market(
            "binance", "spot", "BTCUSDT", "BTC", "USDT",
            last_price=50000, quote_volume_24h=5_000_000, spread_bps=5,
        )
        low_volume = Market(
            "binance", "spot", "ETHUSDT", "ETH", "USDT",
            last_price=3000, quote_volume_24h=10, spread_bps=5,
        )
        wide = Market(
            "binance", "spot", "SOLUSDT", "SOL", "USDT",
            last_price=100, quote_volume_24h=5_000_000, spread_bps=500,
        )
        leveraged = Market(
            "binance", "spot", "BTCUPUSDT", "BTCUP", "USDT",
            last_price=10, quote_volume_24h=5_000_000, spread_bps=5,
        )
        stable = Market(
            "binance", "spot", "USDCUSDT", "USDC", "USDT",
            last_price=1, quote_volume_24h=5_000_000, spread_bps=5,
        )
        self.assertIsNone(filters.reason(good))
        self.assertEqual(filters.reason(low_volume), "low_volume")
        self.assertEqual(filters.reason(wide), "wide_spread")
        self.assertEqual(filters.reason(leveraged), "leveraged")
        self.assertEqual(filters.reason(stable), "stablecoin-base")

    def test_select_eligible_sorts_by_volume_and_caps(self) -> None:
        filters = MarketFilters(max_markets=2)
        markets = [
            Market("binance", "spot", "AUSDT", "A", "USDT", last_price=1, quote_volume_24h=10_000_000),
            Market("binance", "spot", "BUSDT", "B", "USDT", last_price=1, quote_volume_24h=30_000_000),
            Market("binance", "spot", "CUSDT", "C", "USDT", last_price=1, quote_volume_24h=20_000_000),
        ]
        selected = select_eligible(markets, filters)
        self.assertEqual([m.base for m in selected], ["B", "C"])
        self.assertTrue(all(m.is_eligible for m in selected))

    def test_leveraged_detection(self) -> None:
        self.assertTrue(is_leveraged("BTCUP"))
        self.assertTrue(is_leveraged("ETH3L"))
        self.assertTrue(is_leveraged("BTCDOWN"))
        self.assertFalse(is_leveraged("BTC"))
        # Ordinary tickers that merely end in UP must not be filtered out.
        self.assertFalse(is_leveraged("JUP"))
        self.assertFalse(is_leveraged("SUPER"))


class DiscoveryParsingTests(unittest.TestCase):
    def test_binance_discovery(self) -> None:
        info = {
            "symbols": [
                {
                    "symbol": "BTCUSDT",
                    "baseAsset": "BTC",
                    "quoteAsset": "USDT",
                    "status": "TRADING",
                    "isSpotTradingAllowed": True,
                    "filters": [
                        {"filterType": "PRICE_FILTER", "tickSize": "0.01"},
                        {"filterType": "LOT_SIZE", "stepSize": "0.00001"},
                        {"filterType": "NOTIONAL", "minNotional": "10"},
                    ],
                }
            ]
        }
        tickers = [
            {
                "symbol": "BTCUSDT",
                "lastPrice": "50000",
                "bidPrice": "49999",
                "askPrice": "50001",
                "quoteVolume": "125000000",
                "volume": "2500",
            }
        ]
        with patch(
            "tradevidy.markets.requests.get",
            side_effect=[FakeResponse(info), FakeResponse(tickers)],
        ):
            markets = discover_binance_spot()
        self.assertEqual(len(markets), 1)
        market = markets[0]
        self.assertEqual(market.id, "binance:spot:BTCUSDT")
        self.assertEqual(market.symbol, "BTC/USDT")
        self.assertEqual(market.quote_volume_24h, 125_000_000)
        self.assertEqual(market.min_notional, 10)
        self.assertGreater(market.spread_bps, 0)

    def test_okx_discovery(self) -> None:
        instruments = {
            "code": "0",
            "data": [
                {
                    "instId": "BTC-USDT",
                    "baseCcy": "BTC",
                    "quoteCcy": "USDT",
                    "state": "live",
                    "tickSz": "0.1",
                    "lotSz": "0.00000001",
                    "minSz": "0.00001",
                }
            ],
        }
        tickers = {
            "code": "0",
            "data": [
                {
                    "instId": "BTC-USDT",
                    "last": "50000",
                    "bidPx": "49999",
                    "askPx": "50001",
                    "vol24h": "2500",
                    "volCcy24h": "125000000",
                }
            ],
        }
        with patch(
            "tradevidy.markets.requests.get",
            side_effect=[FakeResponse(instruments), FakeResponse(tickers)],
        ):
            markets = discover_okx_spot()
        self.assertEqual(len(markets), 1)
        self.assertEqual(markets[0].id, "okx:spot:BTC-USDT")
        self.assertEqual(markets[0].quote_volume_24h, 125_000_000)

    def test_coinbase_discovery(self) -> None:
        products = {
            "products": [
                {
                    "product_id": "BTC-USD",
                    "base_currency_id": "BTC",
                    "quote_currency_id": "USD",
                    "status": "online",
                    "price": "50000",
                    "volume_24h": "2500",
                    "quote_increment": "0.01",
                    "quote_min_size": "1",
                    "product_type": "SPOT",
                }
            ],
            "num_products": 1,
        }
        with patch(
            "tradevidy.markets.requests.get",
            side_effect=[FakeResponse(products)],
        ):
            markets = discover_coinbase_spot()
        self.assertEqual(len(markets), 1)
        self.assertEqual(markets[0].id, "coinbase:spot:BTC-USD")
        self.assertEqual(markets[0].symbol, "BTC/USD")
        self.assertEqual(markets[0].quote_volume_24h, 125_000_000)


class MarketStorageTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.storage = Storage(Path(self.tmp.name) / "test.db")

    def tearDown(self) -> None:
        self.storage.close()
        self.tmp.cleanup()

    def test_registry_persists_eligibility(self) -> None:
        market = Market(
            "binance", "spot", "BTCUSDT", "BTC", "USDT",
            last_price=50000, quote_volume_24h=5_000_000, spread_bps=5,
        )
        registry = MarketRegistry(self.storage, None, exchanges=("binance",))
        with patch(
            "tradevidy.markets.discover_all",
            return_value=([market], ["binance"]),
        ):
            selected = registry.eligible(
                MarketFilters(min_quote_volume_24h=1_000_000)
            )
        self.assertEqual([m.id for m in selected], [market.id])
        stored = {m.id: m for m in self.storage.get_markets()}[market.id]
        self.assertTrue(stored.is_eligible)
        self.assertIsNone(stored.ineligible_reason)

    def test_market_cache_round_trip_and_reconcile(self) -> None:
        btc = Market(
            "binance", "spot", "BTCUSDT", "BTC", "USDT",
            last_price=50000, quote_volume_24h=1_000_000, is_eligible=True,
        )
        eth = Market(
            "okx", "spot", "ETH-USDT", "ETH", "USDT",
            last_price=3000, quote_volume_24h=500_000,
        )
        self.assertEqual(self.storage.upsert_markets([btc, eth]), 2)
        self.assertTrue(self.storage.market_cache_fresh(1))
        loaded = {m.id: m for m in self.storage.get_markets()}
        self.assertEqual(loaded[btc.id].symbol, "BTC/USDT")
        self.assertTrue(loaded[btc.id].is_eligible)

        # A successful Binance discovery that no longer lists BTCUSDT marks it
        # delisted, but the OKX market is untouched because OKX was not queried.
        self.storage.reconcile_markets([], ["binance"])
        loaded = {m.id: m for m in self.storage.get_markets()}
        self.assertEqual(loaded[btc.id].status, "delisted")
        self.assertEqual(loaded[eth.id].status, "active")


class MigrationTests(unittest.TestCase):
    def test_old_schema_is_preserved(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        path = Path(tmp.name) / "legacy.db"
        conn = sqlite3.connect(path)
        conn.executescript(
            """
            CREATE TABLE candles (
                symbol TEXT NOT NULL,
                timeframe TEXT NOT NULL,
                timestamp INTEGER NOT NULL,
                open REAL NOT NULL,
                high REAL NOT NULL,
                low REAL NOT NULL,
                close REAL NOT NULL,
                volume REAL NOT NULL,
                quote_volume REAL,
                is_closed INTEGER NOT NULL DEFAULT 1,
                source TEXT NOT NULL DEFAULT 'binance',
                fetched_at TEXT NOT NULL,
                PRIMARY KEY (symbol, timeframe, timestamp)
            );
            CREATE TABLE signals (
                id TEXT PRIMARY KEY,
                symbol TEXT NOT NULL,
                timeframe TEXT NOT NULL,
                candle_ts INTEGER NOT NULL,
                close REAL,
                score INTEGER NOT NULL,
                signal TEXT NOT NULL,
                votes TEXT NOT NULL DEFAULT '{}',
                consensus_mode TEXT NOT NULL,
                created_at TEXT NOT NULL,
                UNIQUE (symbol, timeframe, candle_ts, consensus_mode)
            );
            """
        )
        conn.execute(
            "INSERT INTO candles VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            ("BTC/USDT", "1h", 1000, 1, 2, 0.5, 1.5, 10, 15, 1, "binance", "now"),
        )
        conn.execute(
            "INSERT INTO signals VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            ("sig1", "BTC/USDT", "1h", 1000, 1.5, 4, "LONG", '{"rsi":1}', "four_of_five", "now"),
        )
        conn.commit()
        conn.close()

        storage = Storage(path)
        try:
            candles = storage.get_recent_candles("BTC/USDT", "1h")
            self.assertEqual(len(candles), 1)
            self.assertEqual(candles[0]["exchange"], "binance")
            self.assertEqual(candles[0]["instrument_id"], "BTCUSDT")

            signals = storage.get_signals()
            self.assertEqual(len(signals), 1)
            self.assertEqual(signals[0]["exchange"], "binance")
            self.assertEqual(signals[0]["base"], "BTC")
            self.assertEqual(signals[0]["quote"], "USDT")
            self.assertEqual(signals[0]["id"], "sig1")

            # A second open must be idempotent.
            storage.close()
            storage = Storage(path)
            self.assertEqual(storage.counts()["signals"], 1)
        finally:
            storage.close()
            tmp.cleanup()


class FallbackTests(unittest.TestCase):
    def test_fallback_skips_a_different_quote(self) -> None:
        market = Market("binance", "spot", "BTCUSDT", "BTC", "USDT")
        bad = Market("coinbase", "spot", "BTC-USD", "BTC", "USD")
        good = Market("okx", "spot", "BTC-USDT", "BTC", "USDT")

        now_ms = int(time.time() * 1000)
        closed_ts = now_ms - 2 * 60 * 60 * 1000
        okx_payload = {
            "code": "0",
            "data": [
                [
                    str(closed_ts),
                    "100", "110", "90", "105", "10", "1050", "1050", "1",
                ]
            ],
        }

        calls = []

        def fake_get(url, **kwargs):
            calls.append(url)
            if "binance" in url:
                raise RuntimeError("geo-blocked")
            if "okx" in url:
                return FakeResponse(okx_payload)
            raise AssertionError(f"unexpected fallback call: {url}")

        with patch("tradevidy.data.requests.get", side_effect=fake_get):
            candles = fetch_market_ohlcv(
                market,
                "1h",
                limit=10,
                fallbacks=[bad, good],
            )

        self.assertEqual(len(candles), 1)
        # The fallback supplies data, but the market identity stays the one the
        # engine is evaluating; ``source`` records the real venue.
        self.assertEqual(candles[0].exchange, "binance")
        self.assertEqual(candles[0].instrument_id, "BTCUSDT")
        self.assertEqual(candles[0].source, "okx")
        self.assertTrue(any("okx" in url for url in calls))
        self.assertFalse(any("coinbase" in url for url in calls))

    def test_all_sources_failing_raises(self) -> None:
        market = Market("binance", "spot", "BTCUSDT", "BTC", "USDT")
        with patch(
            "tradevidy.data.requests.get", side_effect=RuntimeError("down")
        ):
            with self.assertRaises(DataError):
                fetch_market_ohlcv(market, "1h", limit=10)


class FreshnessTests(unittest.TestCase):
    def test_fresh_and_stale(self) -> None:
        from tradevidy.data import latest_closed_timestamp

        now_ms = int(time.time() * 1000)
        expected = latest_closed_timestamp("1h", now_ms)

        class FakeCandle:
            def __init__(self, ts):
                self.timestamp = ts

        self.assertTrue(candle_is_fresh([FakeCandle(expected)], "1h", now_ms))
        self.assertFalse(
            candle_is_fresh([FakeCandle(expected - 3_600_000)], "1h", now_ms)
        )


class AdditionalExchangeTests(unittest.TestCase):
    """Public OHLCV adapters for the expanded exchange ecosystem."""

    def test_bybit_fetch_returns_closed_candles(self) -> None:
        market = Market("bybit", "spot", "BTCUSDT", "BTC", "USDT")
        now_ms = int(time.time() * 1000)
        open_time = now_ms - 2 * 60 * 60 * 1000
        payload = {
            "retCode": 0,
            "retMsg": "OK",
            "result": [[open_time, "100", "110", "90", "105", "10", "1050"]],
        }
        with patch("tradevidy.data.requests.get", return_value=FakeResponse(payload)) as get:
            candles = _fetch_bybit(market, "1h", 50, 20)
        self.assertEqual(len(candles), 1)
        self.assertEqual(candles[0].exchange, "bybit")
        self.assertEqual(candles[0].source, "bybit")
        self.assertEqual(candles[0].instrument_id, "BTCUSDT")
        self.assertEqual(candles[0].close, 105.0)
        self.assertIn("/v5/market/kline", get.call_args.args[0])
        self.assertEqual(get.call_args.kwargs["params"]["category"], "spot")

    def test_kraken_fetch_returns_closed_candles(self) -> None:
        market = Market("kraken", "spot", "BTCUSD", "BTC", "USD")
        now_ms = int(time.time() * 1000)
        open_time_s = now_ms // 1000 - 2 * 60 * 60
        # Kraken OHLC: [time_s, open, high, low, close, vwap, volume, count]
        payload = {
            "error": [],
            "result": {"BTCUSD": [[open_time_s, "100", "110", "90", "105", "100", "10"]]},
        }
        with patch("tradevidy.data.requests.get", return_value=FakeResponse(payload)) as get:
            candles = _fetch_kraken(market, "1h", 50, 20)
        self.assertEqual(len(candles), 1)
        self.assertEqual(candles[0].exchange, "kraken")
        self.assertEqual(candles[0].source, "kraken")
        self.assertEqual(candles[0].open, 100.0)
        self.assertEqual(candles[0].high, 110.0)
        self.assertEqual(candles[0].low, 90.0)
        self.assertEqual(candles[0].close, 105.0)
        self.assertEqual(candles[0].volume, 10.0)
        self.assertEqual(candles[0].timestamp, open_time_s * 1000)
        self.assertEqual(get.call_args.kwargs["params"]["pair"], "BTCUSD")

    def test_kucoin_fetch_returns_closed_candles(self) -> None:
        market = Market("kucoin", "spot", "BTC-USDT", "BTC", "USDT")
        now_ms = int(time.time() * 1000)
        open_time_s = now_ms // 1000 - 2 * 60 * 60  # KuCoin time is in seconds
        payload = {"code": "200000", "data": [[open_time_s, "100", "105", "110", "90", "10"]]}
        with patch("tradevidy.data.requests.get", return_value=FakeResponse(payload)) as get:
            candles = _fetch_kucoin(market, "1h", 50, 20)
        self.assertEqual(len(candles), 1)
        self.assertEqual(candles[0].exchange, "kucoin")
        self.assertEqual(candles[0].source, "kucoin")
        self.assertEqual(candles[0].close, 105.0)
        self.assertEqual(candles[0].timestamp, open_time_s * 1000)
        self.assertEqual(get.call_args.kwargs["params"]["type"], "1hour")

    def test_htx_fetch_returns_closed_candles(self) -> None:
        market = Market("htx", "spot", "BTCUSDT", "BTC", "USDT")
        now_ms = int(time.time() * 1000)
        open_time = now_ms - 2 * 60 * 60 * 1000
        payload = {"status": "ok", "data": [[open_time, "100", "105", "110", "90", "10"]]}
        with patch("tradevidy.data.requests.get", return_value=FakeResponse(payload)) as get:
            candles = _fetch_htx(market, "1h", 50, 20)
        self.assertEqual(len(candles), 1)
        self.assertEqual(candles[0].exchange, "htx")
        self.assertEqual(candles[0].source, "htx")
        self.assertEqual(candles[0].close, 105.0)
        self.assertIn("/v1/market/history/kline", get.call_args.args[0])

    def test_mexc_fetch_returns_closed_candles(self) -> None:
        market = Market("mexc", "spot", "BTCUSDT", "BTC", "USDT")
        now_ms = int(time.time() * 1000)
        open_time = now_ms - 2 * 60 * 60 * 1000
        payload = [[open_time, "100", "105", "90", "95", "10"]]
        with patch("tradevidy.data.requests.get", return_value=FakeResponse(payload)) as get:
            candles = _fetch_mexc(market, "1h", 50, 20)
        self.assertEqual(len(candles), 1)
        self.assertEqual(candles[0].exchange, "mexc")
        self.assertEqual(candles[0].source, "mexc")
        self.assertEqual(candles[0].close, 95.0)
        self.assertEqual(get.call_args.kwargs["params"]["interval"], "60m")
        self.assertEqual(get.call_args.kwargs["params"]["symbol"], "BTCUSDT")

    def test_bitget_fetch_returns_closed_candles(self) -> None:
        market = Market("bitget", "spot", "BTCUSDT", "BTC", "USDT")
        now_ms = int(time.time() * 1000)
        open_time = now_ms - 2 * 60 * 60 * 1000
        payload = {
            "code": "00000",
            "msg": "success",
            "data": [[open_time, "100", "110", "90", "105", "10"]],
        }
        with patch("tradevidy.data.requests.get", return_value=FakeResponse(payload)) as get:
            candles = _fetch_bitget(market, "1h", 50, 20)
        self.assertEqual(len(candles), 1)
        self.assertEqual(candles[0].exchange, "bitget")
        self.assertEqual(candles[0].source, "bitget")
        self.assertEqual(candles[0].close, 105.0)
        self.assertIn("/api/v2/spot/market/candles", get.call_args.args[0])
        self.assertEqual(get.call_args.kwargs["params"]["granularity"], "1h")
        self.assertEqual(get.call_args.kwargs["params"]["symbol"], "BTCUSDT")


class AdditionalExchangeDiscoveryTests(unittest.TestCase):
    def test_bybit_discovery_parses_spot_tickers(self) -> None:
        payload = {
            "retCode": 0,
            "retMsg": "OK",
            "result": [
                {"symbol": "BTCUSDT", "lastPrice": "50000", "turnover": "123456"},
                {"symbol": "ETHUSDT", "lastPrice": "3000", "turnover": "6543"},
            ],
        }
        with patch("tradevidy.markets.requests.get", return_value=FakeResponse(payload)) as get:
            markets = discover_bybit_spot(timeout=20)
        self.assertEqual(len(markets), 2)
        self.assertEqual(markets[0].exchange, "bybit")
        self.assertEqual(markets[0].instrument_id, "BTCUSDT")
        self.assertEqual(markets[0].base, "BTC")
        self.assertEqual(markets[0].quote, "USDT")
        self.assertIn("/v5/market/tickers", get.call_args.args[0])
        self.assertEqual(get.call_args.kwargs["params"], {"category": "spot"})

    def test_kraken_discovery_parses_spot_tickers(self) -> None:
        payload = {
            "error": [],
            "result": {
                "BTCUSD": {"c": "50000", "v": "1234"},
                "ETHUSD": {"c": "3000", "v": "56"},
            },
        }
        with patch("tradevidy.markets.requests.get", return_value=FakeResponse(payload)) as get:
            markets = discover_kraken_spot(timeout=20)
        self.assertEqual(len(markets), 2)
        self.assertEqual(markets[0].exchange, "kraken")
        self.assertEqual(markets[0].instrument_id, "BTCUSD")
        self.assertEqual(markets[0].base, "BTC")
        self.assertEqual(markets[0].quote, "USD")

    def test_kucoin_discovery_parses_symbols(self) -> None:
        payload = {
            "code": "0",
            "data": [
                {"symbol": "BTC-USDT", "last": "50000", "turnover": "123456"},
                {"symbol": "ETH-USDT", "last": "3000", "turnover": "6543"},
            ],
        }
        with patch("tradevidy.markets.requests.get", return_value=FakeResponse(payload)) as get:
            markets = discover_kucoin_spot(timeout=20)
        self.assertEqual(len(markets), 2)
        self.assertEqual(markets[0].exchange, "kucoin")
        self.assertEqual(markets[0].instrument_id, "BTC-USDT")
        self.assertEqual(markets[0].base, "BTC")
        self.assertEqual(markets[0].quote, "USDT")
        self.assertIn("/api/v1/symbols", get.call_args_list[0].args[0])

    def test_mexc_discovery_parses_default_symbols(self) -> None:
        payload = [
            {"symbol": "BTCUSDT", "lastPrice": "50000", "quoteVolume": "123456"},
            {"symbol": "ETHUSDT", "lastPrice": "3000", "quoteVolume": "6543"},
        ]
        with patch("tradevidy.markets.requests.get", return_value=FakeResponse(payload)) as get:
            markets = discover_mexc_spot(timeout=20)
        self.assertEqual(len(markets), 2)
        self.assertEqual(markets[0].exchange, "mexc")
        self.assertEqual(markets[0].instrument_id, "BTCUSDT")
        self.assertEqual(markets[0].base, "BTC")
        self.assertEqual(markets[0].quote, "USDT")
        self.assertEqual(markets[0].last_price, 50000.0)
        self.assertEqual(markets[0].quote_volume_24h, 123456.0)
        self.assertIn("/api/v3/ticker/24hr", get.call_args.args[0])

    def test_bitget_discovery_parses_spot_tickers(self) -> None:
        payload = {
            "code": "00000",
            "msg": "success",
            "data": [
                {
                    "symbol": "BTCUSDT",
                    "baseCoin": "BTC",
                    "quoteCoin": "USDT",
                    "lastPr": "50000",
                    "bidPr": "49990",
                    "askPr": "50010",
                    "quoteVolume": "123456",
                },
                {
                    "symbol": "ETHUSDT",
                    "baseCoin": "ETH",
                    "quoteCoin": "USDT",
                    "lastPr": "3000",
                    "bidPr": "2990",
                    "askPr": "3010",
                    "quoteVolume": "6543",
                },
            ],
        }
        with patch("tradevidy.markets.requests.get", return_value=FakeResponse(payload)) as get:
            markets = discover_bitget_spot(timeout=20)
        self.assertEqual(len(markets), 2)
        self.assertEqual(markets[0].exchange, "bitget")
        self.assertEqual(markets[0].instrument_id, "BTCUSDT")
        self.assertEqual(markets[0].base, "BTC")
        self.assertEqual(markets[0].quote, "USDT")
        self.assertEqual(markets[0].last_price, 50000.0)
        self.assertEqual(markets[0].quote_volume_24h, 123456.0)
        self.assertEqual(markets[0].spread_bps, 4.0)
        self.assertIn("/api/v2/spot/market/tickers", get.call_args.args[0])


if __name__ == "__main__":
    unittest.main()
