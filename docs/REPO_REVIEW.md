# Repository review

Research pass on the open-source stack proposed in the external architecture
review. Licences and activity were checked against the GitHub API and the
licence files themselves on 2026-12-05. Nothing here is cloned or forked; the
verdict column says how each project is (or is not) used.

## Verdicts

| Repository | Licence (verified) | Activity | Verdict |
|---|---|---|---|
| `marketcalls/openalgo-charts` | **Apache-2.0** | 246★, 1,641 commits, v2.7.5 | **Use as pinned npm dependency** |
| `marketcalls/openalgo` (platform) | **AGPL-3.0** | 3,104★, pushed today | **Do not use** |
| `freqtrade/freqtrade` | **GPL-3.0** | very active | **Do not ship**; local research only |
| `freqtrade/frequi` | **GPL-3.0** | 1,136★ | **Skip** — we build our own UI |
| `tauri-apps/tauri` | **Apache-2.0 / MIT** | 113,557★ | **Use later** (stage 6), as a framework |
| `tradingview/lightweight-charts` | **Apache-2.0** | 18,099★ | **Fallback** chart engine |
| `klinecharts/KLineChart` | **Apache-2.0** | 4,367★ | **Fallback** chart engine |
| `ccxt/ccxt` | **MIT** | 45,091★ | Optional; not needed for five pairs |
| `polakowo/vectorbt` | **Apache-2.0 + Commons Clause** | 10,045★ | **Do not ship** (see below) |
| `Tradoor` | AGPL-3.0 (reported) | — | Reference only |
| `DegenView`, `TradeCanvas`, `Superalgos` | not evaluated | — | Skip for now |

## What checked out in the proposal

The external review was accurate on the substance:

- `openalgo-charts` really is Apache-2.0, dependency-free at runtime, and does
  ship 113 indicators, 90 drawing tools, 13 chart types, replay, alerts, order
  callbacks and a depth ladder.
- It is genuinely a library, not a platform, and it supports custom data feeds.
- Its own yfinance example is a working template for a Python-backed custom
  feed, which is the integration we need.

## What had to change

### 1. Forking OpenAlgo Charts is the wrong move

It is published to npm (`openalgo-charts@2.7.5`). A fork would hand us 1,600
commits of canvas-rendering maintenance. We install it and integrate through
its public `DataFeed` interface.

### 2. "OpenAlgo foundation" conflates two licences

The **charts library** is Apache-2.0. The **OpenAlgo platform** is AGPL-3.0.
Only the library is used. This is exactly the kind of distinction a licence
check exists to catch.

### 3. Freqtrade cannot be part of a shipped product

GPL-3.0 is copyleft. A Tauri desktop build containing Freqtrade code would have
to be released under GPL-3.0. Running it as a separate service is defensible but
adds legal and operational weight.

The usual permissive alternative, `vectorbt`, is **Apache-2.0 plus the Commons
Clause**: it forbids selling a product whose value derives substantially from
it. That is incompatible with a paid TradeVidy tier.

**Decision:** write a small vectorized backtester that imports
`tradevidy/indicators.py`. It guarantees a backtest and a live signal use the
same maths, which is worth more than a large framework anyway. `bt` (MIT) is the
fallback if portfolio accounting grows.

### 4. "Run locally initially" contradicts the core requirement

The external review suggests running the whole system locally and moving to a
server later. TradeVidy's hard requirement is the opposite: nothing may depend
on the user's PC staying on. The existing engine already runs on GitHub Actions
and Cloudflare cron.

The workstation is therefore a **static build plus Supabase reads**. No FastAPI
process is needed until paper trading introduces server-side order state.

### 5. Desktop is last, not first

Tauri wraps the same web build. It adds packaging and signing work but no
product capability, so it stays at stage 6.

### 6. The data feed needs an adapter, not a server

`OpenAlgoDataFeed` speaks to an OpenAlgo server (Indian brokers). We do not run
one. `web/src/feed/marketFeed.ts` implements the same interface directly against
Binance, the Binance public-data mirror, and Coinbase.

## Licence policy

- **Ship:** Apache-2.0, MIT, BSD.
- **Ship with care:** LGPL (dynamic linking only), MPL (file-level copyleft).
- **Do not ship:** GPL-3.0, AGPL-3.0, Commons Clause.
- **Reference only:** AGPL projects may be read for ideas; no code is copied.
- Every dependency addition gets a row in this table before it is merged.
