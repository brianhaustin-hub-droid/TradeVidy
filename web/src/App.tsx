import { useCallback, useEffect, useMemo, useState } from "react";

import { ChartPanel, type MarketStatus } from "./components/ChartPanel";
import { SignalPanel } from "./components/SignalPanel";
import { Watchlist, type Quote } from "./components/Watchlist";
import { fetchBars } from "./feed/marketFeed";
import {
  DEFAULT_INTERVAL,
  DEFAULT_PAIR,
  INTERVALS,
  PAIRS,
  signalsEnabled,
  type Interval,
  type Pair,
} from "./lib/config";
import { formatPct, formatPrice } from "./lib/format";
import {
  fetchPerformance,
  fetchSignals,
  latestBySymbol,
  summarise,
  type PerformanceRow,
  type SignalRow,
} from "./lib/supabase";

const EMPTY_STATUS: MarketStatus = {
  price: null,
  change: null,
  provider: null,
  loading: true,
  error: null,
};

export default function App() {
  const [pair, setPair] = useState<Pair>(DEFAULT_PAIR);
  const [interval, setInterval] = useState<Interval>(DEFAULT_INTERVAL);
  const [signals, setSignals] = useState<SignalRow[]>([]);
  const [performance, setPerformance] = useState<PerformanceRow[]>([]);
  const [status, setStatus] = useState<MarketStatus>(EMPTY_STATUS);
  const [quotes, setQuotes] = useState<Record<string, Quote>>({});
  const [feedNote, setFeedNote] = useState<string | null>(null);

  const handleStatus = useCallback((next: MarketStatus) => {
    setStatus(next);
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

  // Watchlist quotes: two bars per pair is enough for a price and a change.
  useEffect(() => {
    let cancelled = false;

    const load = async () => {
      const next: Record<string, Quote> = {};
      await Promise.all(
        PAIRS.map(async (symbol) => {
          try {
            const { bars } = await fetchBars(symbol, interval, 2);
            const last = bars[bars.length - 1];
            const previous = bars[bars.length - 2];
            if (last) {
              next[symbol] = {
                price: last.close,
                change: previous
                  ? ((last.close - previous.close) / previous.close) * 100
                  : null,
              };
            }
          } catch {
            // One dead pair must not blank the whole list.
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
  }, [interval]);

  const latest = useMemo(() => latestBySymbol(signals, PAIRS), [signals]);
  const activeSignal = latest.get(pair);
  const summary = useMemo(() => summarise(performance), [performance]);

  const symbolById = useMemo(() => {
    const map = new Map<string, string>();
    for (const row of signals) map.set(row.id, row.symbol);
    return map;
  }, [signals]);

  const symbolFor = useCallback(
    (signalId: string) => symbolById.get(signalId) ?? "—",
    [symbolById],
  );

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

        <nav className="pair-tabs" aria-label="Markets">
          {PAIRS.map((symbol) => (
            <button
              key={symbol}
              type="button"
              className={`pair-tab ${symbol === pair ? "is-active" : ""}`}
              onClick={() => setPair(symbol)}
            >
              {symbol.split("/")[0]}
            </button>
          ))}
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
        <Watchlist
          pairs={PAIRS}
          active={pair}
          quotes={quotes}
          signals={latest}
          onSelect={(value) => setPair(value as Pair)}
        />

        <section className="stage" aria-label="Chart">
          <div className="stage-head">
            <div className="stage-symbol">
              <h1>{pair}</h1>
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
            symbol={pair}
            interval={interval}
            signals={signals}
            onStatus={handleStatus}
          />

          <div className="stage-foot">
            <span>
              <b>Consensus</b> RSI · StochRSI · MACD · Bollinger · OBV
            </span>
            <span className="muted">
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
