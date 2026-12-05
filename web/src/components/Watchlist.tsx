import type { SignalRow } from "../lib/supabase";
import { formatPct, formatPrice } from "../lib/format";

export interface Quote {
  price: number;
  change: number | null;
}

interface Props {
  pairs: readonly string[];
  active: string;
  quotes: Record<string, Quote>;
  signals: Map<string, SignalRow>;
  onSelect: (pair: string) => void;
}

export function Watchlist({ pairs, active, quotes, signals, onSelect }: Props) {
  return (
    <aside className="panel watchlist" aria-label="Watchlist">
      <div className="panel-title">
        <span>Markets</span>
        <span className="muted">{pairs.length}</span>
      </div>
      <ul className="watch-rows">
        {pairs.map((pair) => {
          const quote = quotes[pair];
          const signal = signals.get(pair);
          const side = signal?.signal ?? "NONE";
          const change = quote?.change ?? null;
          return (
            <li key={pair}>
              <button
                type="button"
                className={`watch-row ${pair === active ? "is-active" : ""}`}
                onClick={() => onSelect(pair)}
                aria-current={pair === active ? "true" : undefined}
              >
                <span className="watch-sym">
                  <b>{pair.split("/")[0]}</b>
                  <em>/USDT</em>
                </span>
                <span className="watch-num">
                  <b>{quote ? formatPrice(quote.price) : "—"}</b>
                  <em className={change !== null && change < 0 ? "down" : "up"}>
                    {formatPct(change)}
                  </em>
                </span>
                <span className={`tag tag-${side.toLowerCase()}`}>{side}</span>
              </button>
            </li>
          );
        })}
      </ul>
      <div className="watch-foot muted">
        Binance → mirror → Coinbase. No API key required.
      </div>
    </aside>
  );
}
