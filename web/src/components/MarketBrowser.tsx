import { useMemo, useState } from "react";

import { formatPct, formatPrice, formatVolume } from "../lib/format";
import {
  EXCHANGE_LABEL,
  type MarketRow,
  type Quote,
} from "../lib/markets";
import type { SignalRow } from "../lib/supabase";
import { resolveWatchlist } from "../lib/watchlist";

export type BrowserTab = "all" | "scanner" | "watchlist";

interface Props {
  markets: MarketRow[];
  watchlistIds: string[];
  activeId: string;
  tab: BrowserTab;
  search: string;
  quotes: Record<string, Quote>;
  signals: Map<string, SignalRow>;
  loading: boolean;
  onTabChange: (tab: BrowserTab) => void;
  onSearchChange: (value: string) => void;
  onSelect: (market: MarketRow) => void;
  onToggleWatch: (market: MarketRow) => void;
}

function matches(market: MarketRow, needle: string): boolean {
  if (!needle) return true;
  const haystack = [
    market.base,
    market.quote,
    market.symbol,
    market.exchange,
    market.instrument_id,
    EXCHANGE_LABEL[market.exchange] ?? market.exchange,
  ]
    .join(" ")
    .toLowerCase();
  return haystack.includes(needle);
}

export function MarketBrowser({
  markets,
  watchlistIds,
  activeId,
  tab,
  search,
  quotes,
  signals,
  loading,
  onTabChange,
  onSearchChange,
  onSelect,
  onToggleWatch,
}: Props) {
  const watchSet = useMemo(() => new Set(watchlistIds), [watchlistIds]);
  const watchlist = useMemo(
    () => resolveWatchlist(markets, watchlistIds),
    [markets, watchlistIds],
  );

  const exchanges = useMemo(
    () => Array.from(new Set(markets.map((m) => m.exchange))).sort(),
    [markets],
  );
  const [exchangeFilter, setExchangeFilter] = useState<string>("all");
  const [direction, setDirection] = useState<string>("all");
  const [minStrength, setMinStrength] = useState<number>(0);

  const scanner = useMemo(() => {
    return markets
      .filter((market) => {
        const signal = signals.get(market.id);
        if (!(signal && signal.signal !== "NONE")) return false;
        if (direction !== "all" && signal.signal !== direction) return false;
        if (Math.abs(signal.score) < minStrength) return false;
        return true;
      })
      .sort((a, b) => {
        const left = signals.get(a.id)?.candle_ts ?? 0;
        const right = signals.get(b.id)?.candle_ts ?? 0;
        return right - left;
      });
  }, [markets, signals, direction, minStrength]);

  const needle = search.trim().toLowerCase();
  const source =
    tab === "watchlist"
      ? watchlist
      : tab === "scanner"
        ? scanner
        : markets;
  const scoped =
    exchangeFilter === "all"
      ? source
      : source.filter((market) => market.exchange === exchangeFilter);
  const rows = scoped.filter((market) => matches(market, needle));

  return (
    <aside className="panel market-browser" aria-label="Market browser">
      <div className="panel-title">
        <span>Markets</span>
        <span className="muted">{markets.length} live</span>
      </div>

      <div className="browser-tabs" role="tablist" aria-label="Market views">
        <button
          type="button"
          role="tab"
          aria-selected={tab === "all"}
          className={`browser-tab ${tab === "all" ? "is-active" : ""}`}
          onClick={() => onTabChange("all")}
        >
          All
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={tab === "scanner"}
          className={`browser-tab ${tab === "scanner" ? "is-active" : ""}`}
          onClick={() => onTabChange("scanner")}
        >
          Scanner
          {scanner.length ? <em>{scanner.length}</em> : null}
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={tab === "watchlist"}
          className={`browser-tab ${tab === "watchlist" ? "is-active" : ""}`}
          onClick={() => onTabChange("watchlist")}
        >
          Watch
          {watchlist.length ? <em>{watchlist.length}</em> : null}
        </button>
      </div>

      <label className="browser-search">
        <span className="visually-hidden">Search markets</span>
        <input
          type="search"
          value={search}
          placeholder="Search asset, exchange…"
          onChange={(event) => onSearchChange(event.target.value)}
        />
      </label>

      <label className="browser-search">
        <span className="visually-hidden">Filter by exchange</span>
        <select
          value={exchangeFilter}
          onChange={(event) => setExchangeFilter(event.target.value)}
          aria-label="Filter markets by exchange"
        >
          <option value="all">All exchanges</option>
          {exchanges.map((exchange) => (
            <option key={exchange} value={exchange}>
              {EXCHANGE_LABEL[exchange] ?? exchange}
            </option>
          ))}
        </select>
      </label>

      {tab === "scanner" ? (
        <div className="browser-scanner-filters">
          <label className="browser-search">
            <span className="visually-hidden">Filter by signal direction</span>
            <select
              value={direction}
              onChange={(event) => setDirection(event.target.value)}
              aria-label="Filter scanner by signal direction"
            >
              <option value="all">All directions</option>
              <option value="LONG">LONG</option>
              <option value="SHORT">SHORT</option>
            </select>
          </label>
          <label className="browser-search">
            <span className="visually-hidden">Minimum signal strength</span>
            <select
              value={minStrength}
              onChange={(event) => setMinStrength(Number(event.target.value))}
              aria-label="Filter scanner by minimum signal strength"
            >
              <option value={0}>Any strength</option>
              <option value={3}>3+</option>
              <option value={4}>4+</option>
              <option value={5}>5</option>
            </select>
          </label>
        </div>
      ) : null}

      {loading ? (
        <div className="browser-empty">Discovering markets…</div>
      ) : rows.length === 0 ? (
        <div className="browser-empty">
          {tab === "scanner"
            ? "No active signals for this timeframe yet."
            : tab === "watchlist"
              ? "Star a market to add it to your watchlist."
              : "No markets match this search."}
        </div>
      ) : (
        <ul className="market-rows">
          {rows.map((market) => {
            const signal = signals.get(market.id);
            const side = signal?.signal ?? "NONE";
            const quote = quotes[market.id];
            const price = quote?.price ?? market.last_price ?? null;
            const starred = watchSet.has(market.id);
            return (
              <li key={market.id} className="market-item">
                <button
                  type="button"
                  className={`market-row ${
                    market.id === activeId ? "is-active" : ""
                  } ${market.is_eligible ? "" : "is-dim"}`}
                  onClick={() => onSelect(market)}
                  aria-current={market.id === activeId ? "true" : undefined}
                >
                  <span className="market-sym">
                    <b>
                      {market.base}
                      <em>/{market.quote}</em>
                    </b>
                    <small>
                      <span className={`ex-badge ex-${market.exchange}`}>
                        {EXCHANGE_LABEL[market.exchange] ?? market.exchange}
                      </span>
                      <span className="market-vol">
                        {formatVolume(market.quote_volume_24h)}
                      </span>
                    </small>
                  </span>
                  <span className="market-num">
                    <b>{price === null ? "—" : formatPrice(price)}</b>
                    <em
                      className={
                        quote?.change !== null &&
                        quote?.change !== undefined &&
                        quote.change < 0
                          ? "down"
                          : "up"
                      }
                    >
                      {quote ? formatPct(quote.change) : "—"}
                    </em>
                  </span>
                  <span className={`tag tag-${side.toLowerCase()}`}>{side}</span>
                </button>
                <button
                  type="button"
                  className={`star ${starred ? "is-on" : ""}`}
                  aria-label={
                    starred
                      ? `Remove ${market.symbol} from watchlist`
                      : `Add ${market.symbol} to watchlist`
                  }
                  aria-pressed={starred}
                  onClick={() => onToggleWatch(market)}
                >
                  {starred ? "★" : "☆"}
                </button>
              </li>
            );
          })}
        </ul>
      )}

      <div className="watch-foot muted">
        {tab === "scanner"
          ? "Latest closed-candle consensus across every eligible market."
          : "Binance · OKX · Coinbase · Bybit · Kraken · KuCoin · MEXC · HTX · Bitget. Public data, no API key."}
      </div>
    </aside>
  );
}
