# Decision record

Short, dated notes on choices that are expensive to reverse. Newest first.

---

## ADR-007 — A market is `(exchange, market_type, instrument_id)`

**Date:** 2026-12-05
**Status:** accepted

The engine discovers eligible spot markets on Binance, OKX and Coinbase instead
of pinning five pairs. A display symbol is not an identity: the same `BTC/USDT`
on two exchanges is two markets, and `BTC/USD` is not an equivalent fallback for
`BTC/USDT`.

**Why:** a fixed list hides newly listed markets, keeps dead pairs alive, and
silently merges different order books. Exchange-specific instrument ids keep
candles, signals, checkpoints and performance attributable.

**Consequence:** every candle and signal row carries exchange identity. A
fallback is allowed only when base and quote match exactly. Binance spot keeps
the legacy signal hash and checkpoint key so historical records and alert
deduplication continue to work.

---

## ADR-008 — Global exchange coverage grows additively

**Date:** 2026-12-05
**Status:** accepted

The workstation started on Binance/OKX/Coinbase and has since added Bybit,
Kraken, KuCoin, HTX and MEXC through verified public OHLCV endpoints. Discovery
adapters were added per exchange, but the signal engine, freshness guard and
indicator pipeline remain single-implementation and shared by all markets.

**Why:** a three- or five-exchange scanner capped by design is still a scanner
that hides liquidity and signals elsewhere on the market.

**Consequence:** additional exchanges are integrated only through public,
no-key market data, with equivalence-checked fallbacks and per-market
checkpoints. Venues whose public OHLCV endpoints are not yet verified (Bitget,
Gate.io, Bitfinex, Bitstamp, Gemini, Crypto.com and others) are deliberately
excluded from the default discovery set until verified.

---

## ADR-006 — Monorepo, not four forks

**Date:** 2026-12-05
**Status:** accepted

The engine, the workstation, the school and the research code live in one
repository (`TradeVidy`). Each open-source dependency is consumed through its
own package manager, not vendored as a fork.

**Why:** four forked repos means four upgrade paths, four CI setups and licence
bookkeeping in four places. A monorepo keeps one deploy story and one issue
tracker. A fork is only created when we carry a patch upstream will not accept.

---

## ADR-005 — Signals are computed only server-side

**Date:** 2026-12-05
**Status:** accepted

The browser never calculates RSI, MACD or a consensus score. It reads
`public.signals` and draws markers.

**Why:** two implementations of the same rule drift. The alert sent to Telegram
and the marker on the chart must describe the same candle with the same numbers.
The Python engine is the single writer.

**Consequence:** the chart can show indicators for exploration (the library
computes them for display), but those values are never presented as the signal.

---

## ADR-004 — Browser calls exchanges directly, with fallbacks

**Date:** 2026-12-05
**Status:** accepted

The workstation fetches public OHLCV from Binance, then
`data-api.binance.vision`, then Coinbase Exchange. No proxy and no API key.

**Why:** a proxy is another always-on service to pay for and monitor. Public
candles are cacheable and rate limits are generous. The same fallback order
already runs in the Python engine, so both readers fail over the same way.

**Revisit if:** a provider starts requiring a key or blocks browser origins.

---

## ADR-003 — Static frontend for stage 1, no FastAPI yet

**Date:** 2026-12-05
**Status:** accepted

Stage 1 ships as static files (Vite build) plus Supabase reads. The FastAPI
service proposed in the external architecture review is deferred.

**Why:** the hard requirement is that nothing depends on the user's PC staying
on. An always-on API would reintroduce that dependency or a paid host. Static
files plus a managed database satisfy every stage-1 feature.

**Consequence:** paper trading (stage 4) will need server-side order state. That
service will run on a free host and will be introduced with its own ADR.

---

## ADR-002 — Freqtrade is not part of the shipped product

**Date:** 2026-12-05
**Status:** accepted

Freqtrade and FreqUI are GPL-3.0. They are not embedded, linked or distributed
with TradeVidy. Backtesting will use a small vectorized runner that reuses the
engine's own indicator code.

**Why:** GPL-3.0 is copyleft. Shipping a Tauri desktop build that contains
Freqtrade code would require releasing the combined work under GPL-3.0. Running
it as a separate process over HTTP is defensible but adds legal and operational
weight.

**Also rejected:** `vectorbt`, the usual Apache-2.0 answer, is Apache-2.0
**plus the Commons Clause**, which forbids selling a product whose value derives
substantially from it. That is incompatible with a paid TradeVidy tier.

**Consequence:** the backtester is ~150 lines of pandas, sharing
`tradevidy/indicators.py` so a backtest and a live signal can never disagree.
If portfolio accounting grows, `bt` (MIT) is the fallback.

**Allowed:** a developer may run Freqtrade locally for private research. Its
output is data, not code.

---

## ADR-001 — `openalgo-charts` is a pinned dependency, not a fork

**Date:** 2026-12-05
**Status:** accepted

`web/package.json` pins `openalgo-charts@2.7.5`.

**Why:**

| Check | Result |
|---|---|
| Licence | Apache-2.0 (permissive, patent grant) |
| Runtime dependencies | none |
| Tests | 12,553 unit tests, Playwright e2e, size budgets |
| Activity | 1,641 commits, frequent releases |
| Fit | 13 chart types, 113 indicators, 90 drawings, replay, trade layer |
| Integration point | public `DataFeed` interface, already used by its own yfinance example |

Forking would transfer maintenance of a large canvas renderer to a two-person
team for no product advantage.

**Escape hatch:** if the library stalls or a blocking bug appears, the
`DataFeed` boundary means the UI can move to TradingView Lightweight Charts
(Apache-2.0) without touching the engine or the database.
