import type {
  Bar,
  BarsRequest,
  DataFeed,
  SymbolMatch,
  SymbolSearchRequest,
} from "openalgo-charts";

import { INTERVAL_SECONDS, PAIRS, type Interval } from "../lib/config";

/**
 * Market data adapter.
 *
 * Binance is the primary source because it is free, keyless and has deep
 * history. GitHub's US runners are geo-blocked from `api.binance.com`, so the
 * same order of fallbacks the Python engine uses is applied here:
 *
 *   api.binance.com  ->  data-api.binance.vision  ->  Coinbase Exchange
 *
 * Every provider is normalised to the chart's bar shape: UTC seconds, ascending.
 */

export type Provider = "binance" | "binance-vision" | "coinbase";

const BINANCE_HOSTS = [
  "https://api.binance.com",
  "https://data-api.binance.vision",
] as const;

const COINBASE_HOST = "https://api.exchange.coinbase.com";

const BINANCE_INTERVALS: Record<Interval, string> = {
  "1m": "1m",
  "5m": "5m",
  "15m": "15m",
  "1h": "1h",
  "4h": "4h",
  "1d": "1d",
};

const COINBASE_GRANULARITY: Record<Interval, number | null> = {
  "1m": 60,
  "5m": 300,
  "15m": 900,
  "1h": 3600,
  "4h": null, // Coinbase has no 4h bucket; build it from 1h.
  "1d": 86_400,
};

export interface FetchResult {
  bars: Bar[];
  provider: Provider;
}

const binanceSymbol = (pair: string) => pair.replace("/", "");
const coinbaseProduct = (pair: string) => pair.replace("/", "-");

function normaliseInterval(token: string): Interval {
  const value = token as Interval;
  return value in INTERVAL_SECONDS ? value : "1h";
}

function aggregate(bars: Bar[], factor: number): Bar[] {
  const out: Bar[] = [];
  for (let i = 0; i < bars.length; i += factor) {
    const slice = bars.slice(i, i + factor);
    if (!slice.length) continue;
    const first = slice[0];
    const last = slice[slice.length - 1];
    out.push({
      time: first.time,
      open: first.open,
      high: Math.max(...slice.map((b) => b.high)),
      low: Math.min(...slice.map((b) => b.low)),
      close: last.close,
      volume: slice.reduce((sum, b) => sum + (b.volume ?? 0), 0),
    });
  }
  return out;
}

async function fetchBinance(
  host: string,
  pair: string,
  interval: Interval,
  limit: number,
): Promise<Bar[]> {
  const url = new URL(`${host}/api/v3/klines`);
  url.searchParams.set("symbol", binanceSymbol(pair));
  url.searchParams.set("interval", BINANCE_INTERVALS[interval]);
  url.searchParams.set("limit", String(Math.min(Math.max(limit, 2), 1000)));

  const response = await fetch(url, { signal: AbortSignal.timeout(12_000) });
  if (!response.ok) throw new Error(`Binance HTTP ${response.status}`);

  const rows = (await response.json()) as unknown[][];
  return rows.map((row) => ({
    time: Math.floor(Number(row[0]) / 1000),
    open: Number(row[1]),
    high: Number(row[2]),
    low: Number(row[3]),
    close: Number(row[4]),
    volume: Number(row[5]),
  }));
}

async function fetchCoinbase(
  pair: string,
  interval: Interval,
  limit: number,
): Promise<Bar[]> {
  const granularity = COINBASE_GRANULARITY[interval];
  const source = granularity ?? 3600;
  const wanted = granularity ? limit : limit * 4;

  const url = new URL(
    `${COINBASE_HOST}/products/${coinbaseProduct(pair)}/candles`,
  );
  url.searchParams.set("granularity", String(source));

  const response = await fetch(url, { signal: AbortSignal.timeout(12_000) });
  if (!response.ok) throw new Error(`Coinbase HTTP ${response.status}`);

  const rows = (await response.json()) as number[][];
  // Coinbase returns [time, low, high, open, close, volume], newest first.
  const bars = rows
    .slice(0, wanted)
    .map((row) => ({
      time: Number(row[0]),
      low: Number(row[1]),
      high: Number(row[2]),
      open: Number(row[3]),
      close: Number(row[4]),
      volume: Number(row[5]),
    }))
    .sort((a, b) => a.time - b.time);

  return granularity ? bars : aggregate(bars, 4);
}

/** Try each provider in order and return the first usable answer. */
export async function fetchBars(
  pair: string,
  interval: Interval,
  limit = 600,
): Promise<FetchResult> {
  let lastError: unknown;

  for (const host of BINANCE_HOSTS) {
    try {
      const bars = await fetchBinance(host, pair, interval, limit);
      if (bars.length) {
        return {
          bars,
          provider: host.includes("vision") ? "binance-vision" : "binance",
        };
      }
    } catch (error) {
      lastError = error;
    }
  }

  try {
    const bars = await fetchCoinbase(pair, interval, limit);
    if (bars.length) return { bars, provider: "coinbase" };
  } catch (error) {
    lastError = error;
  }

  throw lastError instanceof Error
    ? lastError
    : new Error("No market data provider responded");
}

/** `DataFeed` adapter so the charting library can own its own loading. */
export const marketFeed: DataFeed = {
  async getBars(request: BarsRequest) {
    const interval = normaliseInterval(request.interval);
    const limit = request.countBack ?? 600;
    const { bars } = await fetchBars(request.symbol, interval, limit);
    return bars;
  },

  async searchSymbols(request: SymbolSearchRequest): Promise<SymbolMatch[]> {
    const needle = request.query.trim().toUpperCase();
    return PAIRS.filter((pair) => pair.includes(needle)).map((pair) => ({
      symbol: pair,
      exchange: "BINANCE",
      name: pair.replace("/", " / "),
      assetClass: "crypto",
    }));
  },
};

export const PROVIDER_LABEL: Record<Provider, string> = {
  binance: "Binance",
  "binance-vision": "Binance mirror",
  coinbase: "Coinbase",
};
