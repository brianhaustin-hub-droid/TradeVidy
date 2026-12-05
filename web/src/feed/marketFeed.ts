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
 * Every provider is normalised to the chart's bar shape: UTC seconds,
 * ascending. Binance is tried through both its main host and the public-data
 * mirror; OKX and Coinbase are native. A fallback is used only when it lists
 * the same base and quote, so BTC/USDT never silently becomes BTC/USD.
 */

export type Provider = "binance" | "binance-vision" | "okx" | "coinbase";

export interface InstrumentRef {
  symbol: string;
  exchange: string;
  instrument_id: string;
  base: string;
  quote: string;
}

const BINANCE_HOSTS = [
  "https://api.binance.com",
  "https://data-api.binance.vision",
] as const;

const OKX_HOST = "https://www.okx.com";
const COINBASE_HOST = "https://api.exchange.coinbase.com";

const BINANCE_INTERVALS: Record<Interval, string> = {
  "1m": "1m",
  "5m": "5m",
  "15m": "15m",
  "1h": "1h",
  "4h": "4h",
  "1d": "1d",
};

const OKX_BARS: Record<Interval, string> = {
  "1m": "1m",
  "5m": "5m",
  "15m": "15m",
  "1h": "1H",
  "4h": "4H",
  "1d": "1D",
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

function normaliseInterval(token: string): Interval {
  const value = token as Interval;
  return value in INTERVAL_SECONDS ? value : "1h";
}

function toRef(input: string | InstrumentRef): InstrumentRef {
  if (typeof input !== "string") return input;
  const [base, quote = "USDT"] = input.split("/");
  return {
    symbol: input,
    exchange: "binance",
    instrument_id: input.replace("/", ""),
    base,
    quote,
  };
}

/** Convert a registry row into the shape the feed expects. */
export function instrumentFor(market: {
  symbol: string;
  exchange: string;
  instrument_id: string;
  base: string;
  quote: string;
}): InstrumentRef {
  return {
    symbol: market.symbol,
    exchange: market.exchange,
    instrument_id: market.instrument_id,
    base: market.base,
    quote: market.quote,
  };
}

/** Binance uses concatenated ids; other venues must be translated. */
function binanceSymbol(ref: InstrumentRef): string {
  if (
    ref.exchange === "binance" &&
    ref.instrument_id &&
    !ref.instrument_id.includes("-")
  ) {
    return ref.instrument_id;
  }
  return `${ref.base}${ref.quote}`.toUpperCase();
}

/** OKX uses BASE-QUOTE; translate Binance/Coinbase ids. */
function okxInstrument(ref: InstrumentRef): string {
  if (ref.exchange === "okx" && ref.instrument_id) return ref.instrument_id;
  return `${ref.base}-${ref.quote}`.toUpperCase();
}

function coinbaseProduct(ref: InstrumentRef): string {
  if (ref.exchange === "coinbase" && ref.instrument_id) return ref.instrument_id;
  return `${ref.base}-${ref.quote}`.toUpperCase();
}

/** Rebuild a venue-specific reference while keeping the base and quote. */
function venueRef(
  ref: InstrumentRef,
  exchange: "binance" | "okx" | "coinbase",
  instrumentId: string,
): InstrumentRef {
  return { ...ref, exchange, instrument_id: instrumentId };
}

const binanceVenueRef = (ref: InstrumentRef): InstrumentRef =>
  venueRef(ref, "binance", `${ref.base}${ref.quote}`.toUpperCase());
const okxVenueRef = (ref: InstrumentRef): InstrumentRef =>
  venueRef(ref, "okx", `${ref.base}-${ref.quote}`.toUpperCase());
const coinbaseVenueRef = (ref: InstrumentRef): InstrumentRef =>
  venueRef(ref, "coinbase", `${ref.base}-${ref.quote}`.toUpperCase());

/** Same base and same quote only: a BTC/USD market never substitutes BTC/USDT. */
function fallbackRefs(ref: InstrumentRef): InstrumentRef[] {
  const out: InstrumentRef[] = [];
  if (ref.exchange !== "okx") out.push(okxVenueRef(ref));
  if (ref.exchange !== "coinbase") out.push(coinbaseVenueRef(ref));
  if (ref.exchange !== "binance") out.push(binanceVenueRef(ref));
  return out.filter((candidate) => candidate.quote === ref.quote);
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
  ref: InstrumentRef,
  interval: Interval,
  limit: number,
): Promise<Bar[]> {
  const url = new URL(`${host}/api/v3/klines`);
  url.searchParams.set("symbol", binanceSymbol(ref));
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

async function fetchOkx(
  instrument: string,
  interval: Interval,
  limit: number,
): Promise<Bar[]> {
  const out: Bar[] = [];
  let after: string | null = null;
  let remaining = Math.min(Math.max(limit, 2), 1000);

  while (remaining > 0) {
    const url = new URL(`${OKX_HOST}/api/v5/market/candles`);
    url.searchParams.set("instId", instrument);
    url.searchParams.set("bar", OKX_BARS[interval]);
    url.searchParams.set("limit", String(Math.min(remaining, 300)));
    if (after) url.searchParams.set("after", after);

    const response = await fetch(url, { signal: AbortSignal.timeout(12_000) });
    if (!response.ok) throw new Error(`OKX HTTP ${response.status}`);
    const payload = (await response.json()) as {
      code: string;
      msg?: string;
      data?: string[][];
    };
    if (payload.code !== "0") {
      throw new Error(`OKX ${payload.msg ?? payload.code}`);
    }
    const rows = payload.data ?? [];
    if (!rows.length) break;

    for (const row of rows) {
      if (row[8] !== "1") continue;
      out.push({
        time: Math.floor(Number(row[0]) / 1000),
        open: Number(row[1]),
        high: Number(row[2]),
        low: Number(row[3]),
        close: Number(row[4]),
        volume: Number(row[5]),
      });
    }

    after = rows[rows.length - 1][0];
    remaining -= rows.length;
    if (rows.length < 300) break;
  }

  return out.sort((a, b) => a.time - b.time).slice(-limit);
}

async function fetchCoinbase(
  product: string,
  interval: Interval,
  limit: number,
): Promise<Bar[]> {
  const granularity = COINBASE_GRANULARITY[interval];
  const source = granularity ?? 3600;
  const wanted = granularity ? limit : limit * 4;

  const url = new URL(`${COINBASE_HOST}/products/${product}/candles`);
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

/**
 * Try the native exchange first, then only venues that list the same base and
 * quote. The identity check is structural: every fallback is built from
 * `ref.base`/`ref.quote`, so a USD product can never stand in for a USDT one.
 */
export async function fetchBars(
  input: string | InstrumentRef,
  interval: Interval,
  limit = 600,
): Promise<FetchResult> {
  const ref = toRef(input);
  const errors: unknown[] = [];

  const binanceAttempt = async (ref: InstrumentRef): Promise<FetchResult | null> => {
    for (const host of BINANCE_HOSTS) {
      try {
        const bars = await fetchBinance(host, ref, interval, limit);
        if (bars.length) {
          return {
            bars,
            provider: host.includes("vision") ? "binance-vision" : "binance",
          };
        }
      } catch (error) {
        errors.push(error);
      }
    }
    return null;
  };

  const okxAttempt = async (ref: InstrumentRef): Promise<FetchResult | null> => {
    try {
      const bars = await fetchOkx(okxInstrument(ref), interval, limit);
      return bars.length ? { bars, provider: "okx" } : null;
    } catch (error) {
      errors.push(error);
      return null;
    }
  };

  const coinbaseAttempt = async (ref: InstrumentRef): Promise<FetchResult | null> => {
    try {
      const bars = await fetchCoinbase(coinbaseProduct(ref), interval, limit);
      return bars.length ? { bars, provider: "coinbase" } : null;
    } catch (error) {
      errors.push(error);
      return null;
    }
  };

  const runVenue = async (ref: InstrumentRef): Promise<FetchResult | null> => {
    switch (ref.exchange) {
      case "okx":
        return okxAttempt(ref);
      case "coinbase":
        return coinbaseAttempt(ref);
      default:
        return binanceAttempt(ref);
    }
  };

  const nativeRef =
    ref.exchange === "okx"
      ? okxVenueRef(ref)
      : ref.exchange === "coinbase"
        ? coinbaseVenueRef(ref)
        : binanceVenueRef(ref);
  const nativeResult = await runVenue(nativeRef);
  if (nativeResult) return nativeResult;

  // Equivalent venues only: same base and same quote by construction.
  for (const candidate of fallbackRefs(ref)) {
    const result = await runVenue(candidate);
    if (result) return result;
  }

  const last = errors[errors.length - 1];
  throw last instanceof Error
    ? last
    : new Error("No market data provider responded");
}

let searchUniverse: InstrumentRef[] = PAIRS.map((pair) => toRef(pair));

/** Keep the chart's symbol search in sync with the discovered registry. */
export function setSearchUniverse(instruments: InstrumentRef[]): void {
  if (instruments.length) searchUniverse = instruments;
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
    return searchUniverse
      .filter((ref) =>
        `${ref.symbol} ${ref.exchange} ${ref.instrument_id}`.includes(needle),
      )
      .slice(0, 30)
      .map((ref) => ({
        symbol: ref.symbol,
        exchange: ref.exchange.toUpperCase(),
        name: `${ref.symbol} · ${ref.exchange.toUpperCase()}`,
        assetClass: "crypto",
      }));
  },
};

export const PROVIDER_LABEL: Record<Provider, string> = {
  binance: "Binance",
  "binance-vision": "Binance mirror",
  okx: "OKX",
  coinbase: "Coinbase",
};
