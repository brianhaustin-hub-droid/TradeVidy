# TradeVidy architecture (v2)

> One product, one repository, one engine. The chart is a view; it is never the
> source of truth for a signal.

## 1. The system in one picture

```
                 ┌──────────────────────────────────────────────┐
                 │                 Supabase Postgres             │
                 │  candles · signals · alerts · performance     │
                 │  engine_lock · engine_runs · dispatch_claims  │
                 └───────▲───────────────▲───────────────▲───────┘
                         │ write         │ read          │ read
        ┌────────────────┴───┐     ┌─────┴──────┐  ┌─────┴──────────┐
        │  Python engine      │     │ Telegram   │  │ Web workstation│
        │  (cron, cloud)      │     │ alerts     │  │ (static SPA)   │
        └────────▲────────────┘     └────────────┘  └─────▲──────────┘
                 │ OHLCV                                  │ OHLCV (browser)
        ┌────────┴────────────┐                   ┌───────┴──────────┐
        │ Binance → mirror →  │                   │ Binance → mirror │
        │ Coinbase            │                   │ → Coinbase       │
        └─────────────────────┘                   └──────────────────┘
```

Two independent readers of the same public market data. The engine writes
decisions; the browser only displays them. If the web app is down, alerts keep
flowing. If the engine is down, the chart still works.

## 2. Components

| Component | Location | Runs where | Status |
|---|---|---|---|
| Signal engine | `tradevidy/` | GitHub Actions + Cloudflare cron | Live |
| Alerts | `tradevidy/alerts.py`, `tradevidy/charts.py` | inside the engine | Live |
| Database | Supabase | managed | Live |
| Workstation | `web/` | static host (Cloudflare Pages) | **New** |
| School | `school/` (planned) | static host | Not started |
| Backtesting | `research/` (planned) | local / GitHub Actions | Not started |
| Desktop shell | `desktop/` (planned) | Tauri wrapper | Not started |

## 3. Why this shape

### The engine stays the only writer

Signals are computed on **closed candles** with the same five indicators the
public record is based on. The browser must never recompute a signal from
chart data: two implementations drift, and then the chart and the alert
disagree about the same candle. The chart draws markers from
`public.signals`.

### One signal engine for every discovered market

The dynamic universe is not a Binance-only list grown incrementally. It is a
registry of exchange-specific instruments discovered from public endpoints and
handed to the *same* indicator pipeline. Markets that cannot be analysed fall
back to the configured static pairs rather than receiving a weaker engine.

### Static frontend, no always-on server (stage 1)

The original requirement is that nothing depends on the user's PC. A FastAPI
process would need a host that stays awake, which is exactly the constraint we
are avoiding. Stage 1 needs no server:

- market data comes from public exchange REST endpoints;
- signals and performance come from Supabase REST with RLS;
- the build is a folder of static files.

A backend is added only when a feature genuinely needs server-side state
(paper-trading order books, auth-gated portfolios). At that point it goes to a
free host — never the user's machine.

### Charts are a dependency, not a fork

`openalgo-charts` is Apache-2.0, has zero runtime dependencies, 12,553 tests and
an active release cadence. Forking it would mean owning 1,600 commits of
canvas rendering. We pin `2.7.5` and integrate through its public `DataFeed`
interface. A fork is only justified if we need a patch upstream will not take.

### One strong repo per area

| Area | Choice | License | How we use it |
|---|---|---|---|
| Charting | `marketcalls/openalgo-charts` | Apache-2.0 | npm dependency |
| Exchange data | own adapter (`web/src/feed`) | ours | 80 lines, no dependency |
| Backtesting | own vectorized runner (planned) | ours | reuses the engine's indicator code |
| Desktop | `tauri-apps/tauri` (later) | MIT/Apache-2.0 | framework |
| School | Astro (later) | MIT | framework |

Deliberately **not** used in the shipped product: Freqtrade and FreqUI
(GPL-3.0), Tradoor (AGPL-3.0), vectorbt (Apache-2.0 **plus Commons Clause**,
which forbids selling a product built substantially on it). See
`DECISIONS.md`.

## 4. Data contract

### Market identity

A display symbol is not an identity. `BTC/USDT` on Binance and OKX are two
different markets, and Coinbase `BTC/USD` is not a fallback for `BTC/USDT`.
Every candle and signal row therefore carries:

```
exchange, market_type, instrument_id, base, quote
```

The primary key is `(exchange, market_type, instrument_id, timeframe, timestamp)`
and the signal uniqueness rule is
`(exchange, market_type, instrument_id, timeframe, candle_ts, consensus_mode)`.
Binance spot keeps the legacy signal hash and checkpoint key so historical rows
and deduplication remain valid.

`public.markets` is the discovered registry. The engine refreshes it at most
every `TRADEVIDY_REGISTRY_TTL_HOURS` (default 6), caches it in SQLite and syncs
it to Postgres. Markets missing from a successful discovery are marked
`delisted`; they are never deleted. Only active, liquid, non-leveraged spot
markets with a configured quote are eligible for signals.

### Bars

The chart expects UTC **seconds**, ascending. Binance returns milliseconds;
Coinbase returns seconds, newest first. The adapter normalises both and
aggregates 4h from 1h on Coinbase, which has no native 4h bucket. OKX returns
newest-first rows and is paginated; only `confirm == "1"` bars are kept.

### Signals

`public.signals` is the contract between Python and TypeScript:

```
id, symbol, timeframe, candle_ts (ms), close, score (-5..5),
signal ('LONG'|'SHORT'|'NONE'), votes {rsi,stochrsi,macd,bollinger,obv},
consensus_mode, exchange, market_type, instrument_id, base, quote, created_at
```

Markers are placed at `candle_ts / 1000`, which is the bar's open time, so a
marker lands on the candle that produced the decision.

### Performance

`public.performance` is one row per scored signal: `outcome`, `exit_price`,
`return_pct`. The workstation shows the aggregate and the most recent rows,
losses included. There is no filtered "win rate" anywhere in the UI.

## 5. Failure behaviour

| Failure | Effect | Recovery |
|---|---|---|
| Binance 451 / geo-block | adapter falls back to `data-api.binance.vision` | automatic |
| Both Binance hosts down | adapter falls back to OKX/Coinbase when base+quote match | automatic |
| OKX or Coinbase down | that market is skipped; other markets still run | next cycle |
| Newest candle stale | market is skipped without advancing its checkpoint | next cycle |
| Supabase read fails | chart keeps working, banner shows the error | retry every 60 s |
| Engine misses a run | watchdog dispatches a run | automatic |
| Duplicate trigger | Postgres lock + alert uniqueness | deduplicated |

## 6. What is explicitly out of scope for stage 1

- Real-money order execution.
- User accounts and paid tiers.
- AI/ML signal generation.
- A server that must stay awake.
- Copying the martingale/OTC pattern from competitor screenshots.

## 7. Build order

| Stage | Deliverable | Depends on |
|---|---|---|
| 1 | Workstation: charts, watchlist, signal overlay, track record | done in `web/` |
| 2 | Deploy the static build to Cloudflare Pages | stage 1 |
| 3 | School content site (`school/`) + scam case studies | stage 2 |
| 4 | Paper-trading broker + order ticket | stage 1, small backend |
| 5 | Backtesting with vectorbt + stored results | stage 4 |
| 6 | Tauri desktop package of the same SPA | stage 5 |
