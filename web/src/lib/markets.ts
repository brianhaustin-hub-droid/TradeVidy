/**
 * Dynamic market registry for the workstation.
 *
 * The browser reads `public.markets` (RLS grants select only) and falls back to
 * the five legacy Binance pairs when the registry is empty or Supabase is not
 * configured. A market is identified by exchange + type + instrument id, never
 * by its display symbol alone.
 */

import { PAIRS } from "./config";
import { selectRows } from "./supabase";

export interface MarketRow {
  id: string;
  exchange: string;
  market_type: string;
  instrument_id: string;
  base: string;
  quote: string;
  symbol: string;
  status: string;
  last_price: number | null;
  quote_volume_24h: number | null;
  spread_bps: number | null;
  is_eligible: boolean;
}

export interface Quote {
  price: number;
  change: number | null;
}

export const FALLBACK_MARKETS: MarketRow[] = PAIRS.map((symbol) => {
  const [base, quote] = symbol.split("/");
  return {
    id: `binance:spot:${base}${quote}`,
    exchange: "binance",
    market_type: "spot",
    instrument_id: `${base}${quote}`,
    base,
    quote,
    symbol,
    status: "active",
    last_price: null,
    quote_volume_24h: null,
    spread_bps: null,
    is_eligible: true,
  };
});

export function marketKey(market: MarketRow): string {
  return market.id;
}

/** Same key shape as a market id; tolerates pre-004 signal rows. */
export function signalKey(signal: {
  symbol?: string;
  exchange?: string;
  market_type?: string;
  instrument_id?: string;
}): string {
  const exchange = signal.exchange ?? "binance";
  const marketType = signal.market_type ?? "spot";
  const instrument =
    signal.instrument_id ?? (signal.symbol ?? "").replace("/", "");
  return `${exchange}:${marketType}:${instrument}`;
}

export interface MarketSnapshot {
  markets: MarketRow[];
  live: boolean;
}

export async function fetchMarkets(): Promise<MarketSnapshot> {
  try {
    const query = new URLSearchParams({
      select:
        "id,exchange,market_type,instrument_id,base,quote,symbol,status,last_price,quote_volume_24h,spread_bps,is_eligible",
      status: "eq.active",
      order: "quote_volume_24h.desc.nullslast",
      limit: "1000",
    });
    const rows = await selectRows<MarketRow>("markets", query.toString());
    if (rows.length) return { markets: rows, live: true };
  } catch {
    // Table missing or Supabase unreachable: the workstation stays usable.
  }
  return { markets: FALLBACK_MARKETS, live: false };
}

/** Five sensible defaults: the legacy pairs on Binance, then top markets. */
export function defaultWatchlist(markets: MarketRow[]): MarketRow[] {
  const picked: MarketRow[] = [];
  for (const symbol of PAIRS) {
    const candidates = markets.filter((m) => m.symbol === symbol);
    const chosen =
      candidates.find((m) => m.exchange === "binance") ?? candidates[0];
    if (chosen) picked.push(chosen);
  }
  for (const market of markets) {
    if (picked.length >= 5) break;
    if (!picked.some((m) => m.id === market.id)) picked.push(market);
  }
  return picked.slice(0, 5);
}

export const EXCHANGE_LABEL: Record<string, string> = {
  binance: "Binance",
  okx: "OKX",
  coinbase: "Coinbase",
  bybit: "Bybit",
  kraken: "Kraken",
  kucoin: "KuCoin",
  mexc: "MEXC",
  htx: "HTX",
  bitget: "Bitget",
};
