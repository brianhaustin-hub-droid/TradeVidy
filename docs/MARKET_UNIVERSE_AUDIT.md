# Market-universe audit

Date: 2026-12-05
Scope: every place the current five assets are hardcoded or assumed.

## 1. Executive summary

The engine is **symbol-string based**. A pair is identified only by
`BTC/USDT`; exchange and market type are not part of the identity. That is the
single limitation behind almost every item in the request:

- the watchlist and chart selector are a TypeScript `const`;
- the engine loops over `settings.symbols`, which defaults to five pairs;
- candles are keyed `(symbol, timeframe, timestamp)`, so the same pair on two
  exchanges would overwrite itself;
- signals are keyed `(symbol, timeframe, candle_ts, consensus_mode)`, so a
  Binance and an OKX signal for the same candle collide;
- performance has no exchange/strategy dimension.

Everything else (alerts, dashboard, scheduler) inherits the symbol list from the
engine, so fixing the registry and the identity keys fixes all of them.

## 2. Exact hardcoded lists and assumptions

| # | Location | What is hardcoded | Impact |
|---|---|---|---|
| 1 | `tradevidy/config.py:11` | `DEFAULT_SYMBOLS` = 5 pairs | Every run without `TRADEVIDY_SYMBOLS` processes 5 pairs |
| 2 | `tradevidy/config.py:122` | `parse_symbols(_env("TRADEVIDY_SYMBOLS", ",".join(DEFAULT_SYMBOLS)))` | Empty env silently falls back to 5 |
| 3 | `.github/workflows/engine.yml:52` | `TRADEVIDY_SYMBOLS: ... || 'BTC/USDT,ETH/USDT,SOL/USDT,LINK/USDT,AVAX/USDT'` | Cloud always pins 5 pairs |
| 4 | `web/src/lib/config.ts:9` | `PAIRS = [BTC, ETH, SOL, LINK, AVAX]` | Watchlist, tabs, search, quotes |
| 5 | `web/src/App.tsx:164` | `PAIRS.map(...)` for pair tabs | No discovery |
| 6 | `web/src/App.tsx:105` | `PAIRS.map(...)` for quotes | Quotes only for 5 |
| 7 | `web/src/components/Watchlist.tsx:26` | iterates `pairs` prop | Static |
| 8 | `web/src/feed/marketFeed.ts:9,186` | imports `PAIRS`; `searchSymbols` filters `PAIRS` | Search only 5 |
| 9 | `web/src/feed/marketFeed.ts:55` | `binanceSymbol = pair.replace("/", "")` | No exchange/instrument identity |
| 10 | `tradevidy/data.py:71` | `binance_symbol()` only | No OKX/Coinbase instrument id |
| 11 | `tradevidy/data.py:163` | `coinbase_product = symbol.replace("/", "-")` | Assumes symbol maps 1:1 to product |
| 12 | `tradevidy/engine.py:318` | `for symbol in self.settings.symbols` | Static loop |
| 13 | `tradevidy/engine.py:361` | `--symbols` CLI | Static override |
| 14 | `tradevidy/storage.py:28` | candles PK `(symbol, timeframe, timestamp)` | **Exchange collision** |
| 15 | `tradevidy/storage.py:45` | signals unique `(symbol, timeframe, candle_ts, consensus_mode)` | **Exchange collision** |
| 16 | `sql/001_init.sql:28` | same candles PK | Same |
| 17 | `sql/001_init.sql:49` | same signals unique | Same |
| 18 | `tradevidy/models.py:23` | `make_signal_id` hashes `symbol|timeframe|candle_ts|mode` | Same id on two exchanges |
| 19 | `tradevidy/performance.py:34` | `candles_after(symbol, ...)` | No exchange dimension |
| 20 | `scripts/dashboard.py:124` | `latest.setdefault(row["symbol"], row)` | One row per symbol only |
| 21 | `web/src/lib/supabase.ts:100` | `latestBySymbol` | One row per symbol only |
| 22 | `tradevidy/alerts.py:56` | `signal.symbol` only | Alert does not say which exchange |

## 3. Affected files

Backend: `tradevidy/config.py`, `models.py`, `data.py`, `storage.py`,
`engine.py`, `performance.py`, `supabase_sync.py`, `alerts.py`.
SQL: `sql/001_init.sql` (history), new `sql/004_markets.sql`.
Frontend: `web/src/lib/config.ts`, `lib/supabase.ts`, `feed/marketFeed.ts`,
`App.tsx`, `components/Watchlist.tsx`, `components/SignalPanel.tsx`, plus new
`lib/markets.ts` and `components/MarketBrowser.tsx`.
Scheduler: `.github/workflows/engine.yml`.
Tests: new `tests/test_markets.py`, additions to `tests/test_storage.py`,
`tests/test_cloud.py`.

## 4. Identity model (the fix)

A market is identified by three values, never by `symbol` alone:

```
(exchange, market_type, instrument_id)
```

Examples:

| Exchange | Market type | Instrument id | Display symbol |
|---|---|---|---|
| binance | spot | `BTCUSDT` | `BTC/USDT` |
| okx | spot | `BTC-USDT` | `BTC/USDT` |
| coinbase | spot | `BTC-USDT` | `BTC/USDT` |
| coinbase | spot | `BTC-USD` | `BTC/USD` |

`BTC/USDT` on Binance and `BTC/USDT` on OKX are **different markets**. They
share a display symbol but never share a row. `BTC/USD` on Coinbase is a
different quote and is **not** an equivalent fallback for `BTC/USDT`.

## 5. Migration requirements

All migrations are additive and preserve existing rows.

### Candles
1. Add `exchange text not null default 'binance'`,
   `market_type text not null default 'spot'`,
   `instrument_id text not null default ''`.
2. Backfill `instrument_id = replace(symbol, '/', '')` for legacy rows.
3. Replace PK `(symbol, timeframe, timestamp)` with
   `(exchange, market_type, instrument_id, timeframe, timestamp)`.
4. Keep the `(symbol, timeframe, timestamp)` index for chart queries.

### Signals
1. Add `exchange`, `market_type`, `instrument_id`, `base`, `quote`.
2. Backfill `instrument_id`, `base`, `quote` from the legacy symbol.
3. Replace unique `(symbol, timeframe, candle_ts, consensus_mode)` with
   `(exchange, market_type, instrument_id, timeframe, candle_ts, consensus_mode)`.
4. Backfill `base/quote` with `split_part`.

### New `markets` table
`id`, `exchange`, `market_type`, `instrument_id`, `base`, `quote`, `symbol`,
`status`, precision fields, `min_notional`, `tick_size`, `last_price`,
`volume_24h`, `quote_volume_24h`, `spread_bps`, `is_eligible`,
`ineligible_reason`, `first_seen`, `last_seen`, `updated_at`.

Public read via RLS; service-role writes. The browser uses it to build
All Markets, Signal Scanner and My Watchlist.

### Performance
No column change is needed: `performance` joins `signals` on `signal_id`, so
`exchange`, `market_type`, `timeframe` and `consensus_mode` (the strategy) are
already available. Add a `performance_by_market` view for the dashboard.

## 6. Data-source plan (public, no keys)

| Exchange | Discovery | Candles | 24h stats |
|---|---|---|---|
| Binance Spot | `/api/v3/exchangeInfo` | `/api/v3/klines` | `/api/v3/ticker/24hr` |
| Binance mirror | same, `data-api.binance.vision` | same | same |
| OKX Spot | `/api/v5/public/instruments?instType=SPOT` | `/api/v5/market/candles` | `/api/v5/market/tickers?instType=SPOT` |
| Coinbase Advanced Spot | `/api/v3/brokerage/market/products` | `/api/v3/brokerage/market/products/{id}/candles` or Exchange `/products/{id}/candles` | included in products |
| Bybit Spot | `/v5/market/tickers?category=spot` | `/v5/market/kline?category=spot&symbol=BTCUSDT&interval=60` | included in tickers |
| Kraken Spot | `/0/public/Ticker` | `/0/public/OHLC?pair=XBTUSD&interval=60` | included in ticker |
| KuCoin Spot | `/api/v1/symbols` | `/api/v1/market/candles?symbol=BTC-USDT&type=1hour` | `/api/v1/market/stats?symbol=...` |
| MEXC Spot | `/api/v3/defaultSymbols` | `/api/v3/klines?symbol=BTCUSDT&interval=1h` | `/api/v3/ticker/24hr` |
| HTX Spot | `/v1/symbols` (instrument list) | `/v1/market/history/kline?symbol=btcusdt&period=60min` | included in kline payload |

Fallbacks remain exchange-pair scoped: Binance `BTC/USDT` may fall back to OKX
`BTC/USDT`; it may never fall back to Coinbase `BTC/USD`. The same rule now
applies to every additional exchange adapter.

## 6.1 Expanded exchange coverage (implemented)

- Adapters added in this pass: Bybit, Kraken, KuCoin, HTX, MEXC (public OHLCV).
- Discovery adapters added: Bybit (`/v5/market/tickers?category=spot`),
  Kraken (`/0/public/Ticker`), KuCoin (`/api/v1/symbols`), MEXC (`/api/v3/defaultSymbols`).
- The signal engine, freshness guard, indicators and consensus are shared by
  every discovered market; no market receives a weaker engine.
- Pending official verification: Bitget, Gate.io, Bitfinex, Bitstamp, Gemini,
  Crypto.com Exchange, and any other venue identified later. Those stay out of
  the default discovery set until their public OHLCV endpoints are verified.

## 7. Filters (configurable)

- quote asset in `USDT, USDC, USD` (configurable);
- 24h quote volume ≥ `TRADEVIDY_MIN_QUOTE_VOLUME` (default 1,000,000);
- spread ≤ `TRADEVIDY_MAX_SPREAD_BPS` (default 100 bps) when a bid/ask exists;
- minimum notional ≥ `TRADEVIDY_MIN_NOTIONAL` (default 10);
- exclude leveraged tokens (`UP`, `DOWN`, `BULL`, `BEAR`, `3L`, `3S`, ...);
- exclude stablecoin bases (USDT, USDC, DAI, ...);
- status must be active;
- cap at `TRADEVIDY_MAX_MARKETS` (default 60) sorted by quote volume.

## 8. Freshness rule

A signal is generated only when the newest closed candle is the expected
latest closed candle for the timeframe. A lagging exchange is skipped and
retried on the next run; the checkpoint is not advanced.

## 9. What does not change

- The five indicators and the consensus rules.
- The Supabase distributed lock and dispatch dedupe.
- The GitHub Actions / Cloudflare trigger model.
- Existing signal IDs for Binance spot (backward compatible hash).
- Existing rows: no `DELETE`, no `TRUNCATE`, no rewrite of `return_pct`.

## 10. Implementation status

- Registry/discovery/filters: `tradevidy/markets.py`.
- Identity-aware models and signal ids: `tradevidy/models.py`.
- Additive SQLite migration + market cache: `tradevidy/storage.py`.
- OKX candles, market-aware fallbacks, freshness: `tradevidy/data.py`.
- Dynamic universe, per-market checkpoints, alert dedupe: `tradevidy/engine.py`.
- Market sync and state hydration: `tradevidy/supabase_sync.py`.
- Additive Postgres migration + performance view: `sql/004_markets.sql`.
- Workstation All Markets / Signal Scanner / My Watchlist: `web/src/components/MarketBrowser.tsx`, `web/src/lib/markets.ts`.
- Tests: `tests/test_markets.py` and cloud/storage coverage.
- Expanded exchange adapters (Bybit, Kraken, KuCoin, HTX, MEXC): `tradevidy/data.py`, `tradevidy/markets.py`.
- Frontend exchange filter: `web/src/components/MarketBrowser.tsx`.
