import { useCallback, useEffect, useMemo, useState } from "react";

import { ChartPanel, type MarketStatus } from "./components/ChartPanel";
import {
  MarketBrowser,
  type BrowserTab,
} from "./components/MarketBrowser";
import { SignalPanel } from "./components/SignalPanel";
import {
  fetchBars,
  instrumentFor,
  PROVIDER_LABEL,
  setSearchUniverse,
} from "./feed/marketFeed";
import {
  DEFAULT_INTERVAL,
  INTERVALS,
  signalsEnabled,
  type Interval,
} from "./lib/config";
import { formatPct, formatPrice } from "./lib/format";
import {
  defaultWatchlist,
  EXCHANGE_LABEL,
  FALLBACK_MARKETS,
  fetchMarkets,
  signalKey,
  type MarketRow,
  type Quote,
} from "./lib/markets";
import {
  fetchPerformance,
  fetchSignals,
  summarise,
  type PerformanceRow,
  type SignalRow,
} from "./lib/supabase";
import {
  loadWatchlist,
  resolveWatchlist,
  saveWatchlist,
} from "./lib/watchlist";

const EMPTY_STATUS: MarketStatus = {
  price: null,
  change: null,
  provider: null,
  loading: true,
  error: null,
};

const QUOTE_LIMIT = 10;

function initialWatchlistIds(): string[] {
  const stored = loadWatchlist();
  if (stored.length) return stored;
  return defaultWatchlist(FALLBACK_MARKETS).map((market) => market.id);
}

export default function App() {
  const [markets, setMarkets] = useState<MarketRow[]>(FALLBACK_MARKETS);
  const [watchlistIds, setWatchlistIds] = useState<string[]>(initialWatchlistIds);
  const [selectedId, setSelectedId] = useState<string>(
    () => initialWatchlistIds()[0] ?? FALLBACK_MARKETS[0].id,
  );
  const [tab, setTab] = useState<BrowserTab>("all");
  const [search, setSearch] = useState("");
  const [interval, setInterval] = useState<Interval>(DEFAULT_INTERVAL);
  const [signals, setSignals] = useState<SignalRow[]>([]);
  const [performance, setPerformance] = useState<PerformanceRow[]>([]);
  const [status, setStatus] = useState<MarketStatus>(EMPTY_STATUS);
  const [quotes, setQuotes] = useState<Record<string, Quote>>({});
  const [feedNote, setFeedNote] = useState<string | null>(null);
  const [loadingMarkets, setLoadingMarkets] = useState(true);

  const handleStatus = useCallback((next: MarketStatus) => {
    setStatus(next);
  }, []);

  const watchlist = useMemo(
    () => resolveWatchlist(markets, watchlistIds),
    [markets, watchlistIds],
  );

  const selected = useMemo(
    () =>
      markets.find((market) => market.id === selectedId) ??
      watchlist[0] ??
      markets[0] ??
      FALLBACK_MARKETS[0],
    [markets, selectedId, watchlist],
  );

  // Dynamic registry: discovered pairs, refreshed periodically.
  useEffect(() => {
    let cancelled = false;

    const load = async () => {
      const snapshot = await fetchMarkets();
      if (cancelled) return;

      setMarkets(snapshot.markets);
      setLoadingMarkets(false);
      if (snapshot.live) {
        setSearchUniverse(snapshot.markets.map(instrumentFor));
        setWatchlistIds((current) => {
          const valid = current.filter((id) =>
            snapshot.markets.some((market) => market.id === id),
          );
          if (valid.length) return valid;
          const defaults = defaultWatchlist(snapshot.markets).map(
            (market) => market.id,
          );
          saveWatchlist(defaults);
          return defaults;
        });
        setSelectedId((current) =>
          snapshot.markets.some((market) => market.id === current)
            ? current
            : (defaultWatchlist(snapshot.markets)[0]?.id ??
              snapshot.markets[0].id),
        );
      }
    };

    void load();
    const timer = window.setInterval(() => void load(), 300_000);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, []);

  // Signals for the selected timeframe, refreshed once a minute.
  useEffect(() => {
    if (!signalsEnabled) return;
    let cancelled = false;

    const load = async () => {
      try {
        const rows = await fetchSignals(interval);
        if (!cancelled) {
          setSignals(rows);
          setFeedNote(null);
        }
      } catch (error) {
        if (!cancelled) {
          setFeedNote(
            error instanceof Error ? error.message : "Signals unavailable",
          );
        }
      }
    };

    void load();
    const timer = window.setInterval(() => void load(), 60_000);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [interval]);

  // Public performance record.
  useEffect(() => {
    if (!signalsEnabled) return;
    let cancelled = false;

    const load = async () => {
      try {
        const rows = await fetchPerformance();
        if (!cancelled) setPerformance(rows);
      } catch {
        // The chart still works without the record.
      }
    };

    void load();
    const timer = window.setInterval(() => void load(), 300_000);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, []);

  // Live quotes for the watchlist only; the registry covers everything else.
  useEffect(() => {
    let cancelled = false;

    const load = async () => {
      const next: Record<string, Quote> = {};
      await Promise.all(
        watchlist.slice(0, QUOTE_LIMIT).map(async (market) => {
          try {
            const { bars } = await fetchBars(
              instrumentFor(market),
              interval,
              2,
            );
            const last = bars[bars.length - 1];
            const previous = bars[bars.length - 2];
            if (last) {
              next[market.id] = {
                price: last.close,
                change: previous
                  ? ((last.close - previous.close) / previous.close) * 100
                  : null,
              };
            }
          } catch {
            // One dead market must not blank the whole list.
          }
        }),
      );
      if (!cancelled) setQuotes(next);
    };

    void load();
    const timer = window.setInterval(() => void load(), 45_000);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [watchlist, interval]);

  const latest = useMemo(() => {
    const map = new Map<string, SignalRow>();
    for (const row of signals) {
      const key = signalKey(row);
      if (!map.has(key)) map.set(key, row);
    }
    return map;
  }, [signals]);

  const activeSignal = latest.get(selected.id);
  const summary = useMemo(() => summarise(performance), [performance]);

  const symbolById = useMemo(() => {
    const map = new Map<string, string>();
    for (const row of signals) {
      const exchange = row.exchange ?? "binance";
      map.set(row.id, `${row.symbol} · ${EXCHANGE_LABEL[exchange] ?? exchange}`);
    }
    return map;
  }, [signals]);

  const symbolFor = useCallback(
    (signalId: string) => symbolById.get(signalId) ?? "—",
    [symbolById],
  );

  const toggleWatch = useCallback((market: MarketRow) => {
    setWatchlistIds((current) => {
      const next = current.includes(market.id)
        ? current.filter((id) => id !== market.id)
        : [...current, market.id];
      saveWatchlist(next);
      return next;
    });
  }, []);

  const selectMarket = useCallback((market: MarketRow) => {
    setSelectedId(market.id);
  }, []);

  const changeClass =
    status.change !== null && status.change < 0 ? "down" : "up";

  return (
    <div className="app">
      <header className="topbar">
        <div className="brand">
          <span className="brand-mark" aria-hidden="true" />
          <span className="brand-name">
            Trade<em>Vidy</em>
          </span>
          <span className="brand-sub">Workstation</span>
        </div>

        <nav className="pair-tabs" aria-label="My watchlist">
          {watchlist.length === 0 ? (
            <button
              type="button"
              className="pair-tab"
              onClick={() => setTab("all")}
            >
              + Add markets
            </button>
          ) : (
            watchlist.map((market) => (
              <button
                key={market.id}
                type="button"
                className={`pair-tab ${
                  market.id === selected.id ? "is-active" : ""
                }`}
                title={`${market.symbol} · ${
                  EXCHANGE_LABEL[market.exchange] ?? market.exchange
                }`}
                onClick={() => selectMarket(market)}
              >
                <span className={`ex-dot ex-${market.exchange}`} />
                {market.base}
              </button>
            ))
          )}
        </nav>

        <div className="interval-pills" aria-label="Timeframe">
          {INTERVALS.map((value) => (
            <button
              key={value}
              type="button"
              className={`interval ${value === interval ? "is-active" : ""}`}
              onClick={() => setInterval(value)}
            >
              {value}
            </button>
          ))}
        </div>

        <div className="topbar-status">
          <span
            className={`dot ${
              status.error ? "dot-bad" : status.loading ? "dot-warn" : "dot-ok"
            }`}
          />
          {status.error ? "data error" : status.loading ? "loading" : "live"}
        </div>
      </header>

      {!signalsEnabled ? (
        <div className="banner">
          Chart data is live. Add <code>VITE_SUPABASE_URL</code> and{" "}
          <code>VITE_SUPABASE_ANON_KEY</code> to <code>web/.env.local</code> to
          overlay signals and the public track record.
        </div>
      ) : null}
      {feedNote ? <div className="banner banner-warn">{feedNote}</div> : null}

      <main className="workspace">
        <MarketBrowser
          markets={markets}
          watchlistIds={watchlistIds}
          activeId={selected.id}
          tab={tab}
          search={search}
          quotes={quotes}
          signals={latest}
          loading={loadingMarkets}
          onTabChange={setTab}
          onSearchChange={setSearch}
          onSelect={selectMarket}
          onToggleWatch={toggleWatch}
        />

        <section className="stage" aria-label="Chart">
          <div className="stage-head">
            <div className="stage-symbol">
              <h1>{selected.symbol}</h1>
              <span className={`ex-badge ex-${selected.exchange}`}>
                {EXCHANGE_LABEL[selected.exchange] ?? selected.exchange}
              </span>
              <span
                className="stage-instrument"
                title={`Instrument id: ${selected.instrument_id}`}
              >
                {selected.instrument_id}
              </span>
              <span className="stage-interval">{interval}</span>
              {activeSignal && activeSignal.signal !== "NONE" ? (
                <span
                  className={`pill pill-${activeSignal.signal.toLowerCase()}`}
                >
                  {activeSignal.signal} {activeSignal.score > 0 ? "+" : ""}
                  {activeSignal.score}
                </span>
              ) : null}
            </div>
            <div className="stage-price">
              <b>{status.price === null ? "—" : formatPrice(status.price)}</b>
              <span className={changeClass}>{formatPct(status.change)}</span>
            </div>
          </div>

          <ChartPanel
            market={selected}
            interval={interval}
            signals={signals}
            onStatus={handleStatus}
          />

          <div className="stage-foot">
            <span>
              <b>Consensus</b> RSI · StochRSI · MACD · Bollinger · OBV
            </span>
            <span className="muted">
              {status.provider
                ? `Feed: ${PROVIDER_LABEL[status.provider]} · `
                : ""}
              Signals are computed server-side on closed candles and stored in
              Supabase. The chart only displays them.
            </span>
          </div>
        </section>

        <SignalPanel
          signal={activeSignal}
          summary={summary}
          recent={performance.slice(0, 8)}
          symbolFor={symbolFor}
        />
      </main>
    </div>
  );
}
