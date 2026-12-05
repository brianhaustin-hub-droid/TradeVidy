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

export type Provider =
  | "binance"
  | "binance-vision"
  | "okx"
  | "coinbase"
  | "bybit"
  | "kraken"
  | "kucoin"
  | "mexc"
  | "htx"
  | "bitget";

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

function venueRef(
  ref: InstrumentRef,
  exchange: string,
  instrumentId: string,
): InstrumentRef {
  return { ...ref, exchange, instrument_id: instrumentId };
}

function instrumentForExchange(ref: InstrumentRef, exchange: string): string {
  switch (exchange) {
    case "binance":
      return ref.instrument_id && !ref.instrument_id.includes("-")
        ? ref.instrument_id
        : `${ref.base}${ref.quote}`.toUpperCase();
    case "okx":
      return ref.instrument_id ? ref.instrument_id : `${ref.base}-${ref.quote}`.toUpperCase();
    case "coinbase":
      return ref.instrument_id ? ref.instrument_id : `${ref.base}-${ref.quote}`.toUpperCase();
    case "bybit":
      return ref.instrument_id ? ref.instrument_id : `${ref.base}${ref.quote}`.toUpperCase();
    case "kraken": {
      if (ref.instrument_id) return ref.instrument_id;
      const base = ref.base === "BTC" ? "XBT" : ref.base === "ETH" ? "XETH" : ref.base;
      return `${base}${ref.quote}`.toUpperCase();
    }
    case "kucoin":
      return ref.instrument_id ? ref.instrument_id : `${ref.base}-${ref.quote}`.toUpperCase();
    case "mexc":
      return ref.instrument_id ? ref.instrument_id.replace(/_/g, "") : `${ref.base}${ref.quote}`.toUpperCase();
    case "htx":
      return ref.instrument_id ? ref.instrument_id.toLowerCase() : `${ref.base}${ref.quote}`.toLowerCase();
    case "bitget":
      return ref.instrument_id ? ref.instrument_id : `${ref.base}${ref.quote}`.toUpperCase();
    default:
      return `${ref.base}${ref.quote}`.toUpperCase();
  }
}

const binanceVenueRef = (ref: InstrumentRef): InstrumentRef =>
  venueRef(ref, "binance", instrumentForExchange(ref, "binance"));
const okxVenueRef = (ref: InstrumentRef): InstrumentRef =>
  venueRef(ref, "okx", instrumentForExchange(ref, "okx"));
const coinbaseVenueRef = (ref: InstrumentRef): InstrumentRef =>
  venueRef(ref, "coinbase", instrumentForExchange(ref, "coinbase"));
const bybitVenueRef = (ref: InstrumentRef): InstrumentRef =>
  venueRef(ref, "bybit", instrumentForExchange(ref, "bybit"));
const krakenVenueRef = (ref: InstrumentRef): InstrumentRef =>
  venueRef(ref, "kraken", instrumentForExchange(ref, "kraken"));
const kucoinVenueRef = (ref: InstrumentRef): InstrumentRef =>
  venueRef(ref, "kucoin", instrumentForExchange(ref, "kucoin"));
const mexcVenueRef = (ref: InstrumentRef): InstrumentRef =>
  venueRef(ref, "mexc", instrumentForExchange(ref, "mexc"));
const htxVenueRef = (ref: InstrumentRef): InstrumentRef =>
  venueRef(ref, "htx", instrumentForExchange(ref, "htx"));
const bitgetVenueRef = (ref: InstrumentRef): InstrumentRef =>
  venueRef(ref, "bitget", instrumentForExchange(ref, "bitget"));

const bybitInstrument = (ref: InstrumentRef): string => instrumentForExchange(ref, "bybit");
const krakenInstrument = (ref: InstrumentRef): string => instrumentForExchange(ref, "kraken");
const kucoinInstrument = (ref: InstrumentRef): string => instrumentForExchange(ref, "kucoin");
const mexcInstrument = (ref: InstrumentRef): string => instrumentForExchange(ref, "mexc");
const htxInstrument = (ref: InstrumentRef): string => instrumentForExchange(ref, "htx");
const bitgetInstrument = (ref: InstrumentRef): string => instrumentForExchange(ref, "bitget");

/** Same base and same quote only: a BTC/USD market never substitutes BTC/USDT. */
function fallbackRefs(ref: InstrumentRef): InstrumentRef[] {
  const venues: Array<[string, (r: InstrumentRef) => InstrumentRef]> = [
    ["okx", okxVenueRef],
    ["coinbase", coinbaseVenueRef],
    ["binance", binanceVenueRef],
    ["bybit", bybitVenueRef],
    ["kraken", krakenVenueRef],
    ["kucoin", kucoinVenueRef],
    ["mexc", mexcVenueRef],
    ["htx", htxVenueRef],
    ["bitget", bitgetVenueRef],
  ];
  const out: InstrumentRef[] = [];
  for (const [exchange, build] of venues) {
    if (exchange === ref.exchange) continue;
    const candidate = build(ref);
    if (candidate.quote === ref.quote) out.push(candidate);
  }
  return out;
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

const BYBIT_HOST = "https://api.bybit.com";
const KRAKEN_HOST = "https://api.kraken.com";
const KUCOIN_HOST = "https://api.kucoin.com";
const HTX_HOST = "https://api.htx.com";
const MEXC_HOST = "https://api.mexc.com";
const BITGET_HOST = "https://api.bitget.com";

const BYBIT_INTERVALS: Partial<Record<Interval, string>> = {
  "1m": "1",
  "5m": "5",
  "15m": "15",
  "1h": "60",
  "4h": "240",
};

const KRAKEN_INTERVALS: Partial<Record<Interval, string>> = {
  "1m": "1",
  "5m": "5",
  "15m": "15",
  "1h": "60",
  "4h": "240",
  "1d": "1440",
};

const KUCOIN_TYPES: Partial<Record<Interval, string>> = {
  "1m": "1min",
  "5m": "5min",
  "15m": "15min",
  "1h": "1hour",
  "4h": "4hour",
  "1d": "1day",
};

const KUCOIN_MINUTES: Partial<Record<Interval, number>> = {
  "1m": 1,
  "5m": 5,
  "15m": 15,
  "1h": 60,
  "4h": 240,
  "1d": 1440,
};

const HTX_PERIODS: Partial<Record<Interval, string>> = {
  "1m": "1min",
  "5m": "5min",
  "15m": "15min",
  "1h": "60min",
  "4h": "4hour",
  "1d": "1day",
};

const HTX_MINUTES: Partial<Record<Interval, number>> = {
  "1m": 1,
  "5m": 5,
  "15m": 15,
  "1h": 60,
  "4h": 240,
  "1d": 1440,
};

const MEXC_INTERVALS: Partial<Record<Interval, string>> = {
  "1m": "1m",
  "5m": "5m",
  "15m": "15m",
  "1h": "60m",
  "4h": "4h",
  "1d": "1d",
};

const MEXC_MINUTES: Partial<Record<Interval, number>> = {
  "1m": 1,
  "5m": 5,
  "15m": 15,
  "1h": 60,
  "4h": 240,
  "1d": 1440,
};

const BITGET_GRANULARITIES: Partial<Record<Interval, string>> = {
  "1m": "1min",
  "5m": "5min",
  "15m": "15min",
  "1h": "1h",
  "4h": "4h",
  "1d": "1day",
};

const BITGET_MINUTES: Partial<Record<Interval, number>> = {
  "1m": 1,
  "5m": 5,
  "15m": 15,
  "1h": 60,
  "4h": 240,
  "1d": 1440,
};

async function fetchBybit(
  instrument: string,
  interval: Interval,
  limit: number,
): Promise<Bar[]> {
  const url = new URL(`${BYBIT_HOST}/v5/market/kline`);
  url.searchParams.set("category", "spot");
  url.searchParams.set("symbol", instrument);
  url.searchParams.set("interval", String(BYBIT_INTERVALS[interval] ?? "60"));
  url.searchParams.set("limit", String(Math.min(Math.max(limit, 2), 1000)));

  const response = await fetch(url, { signal: AbortSignal.timeout(12_000) });
  if (!response.ok) throw new Error(`Bybit HTTP ${response.status}`);
  const payload = (await response.json()) as {
    retCode?: number;
    retMsg?: string;
    result?: unknown[] | { list?: unknown[] };
  };
  if (Number(payload.retCode ?? 0) !== 0) {
    throw new Error(`Bybit ${payload.retMsg ?? payload.retCode ?? "error"}`);
  }
  const minutes = Number(BYBIT_INTERVALS[interval] ?? "60");
  const raw = payload.result;
  const rows: unknown[][] = [];
  const candidates: unknown[] = Array.isArray(raw)
    ? raw
    : ((raw as { list?: unknown[] } | undefined)?.list ?? []);
  for (const item of candidates) {
    if (Array.isArray(item)) rows.push(item);
  }

  const nowMs = Date.now();
  const byTime = new Map<number, Bar>();
  for (const row of rows) {
    if (!Array.isArray(row) || row.length < 6) continue;
    const openTime = Number(row[0]);
    const open = Number(row[1]);
    const high = Number(row[2]);
    const low = Number(row[3]);
    const close = Number(row[4]);
    const volume = Number(row[5]);
    if (nowMs < openTime + minutes * 60_000) continue;
    if (!open || !high || !low || !close) continue;
    byTime.set(openTime, {
      time: Math.floor(openTime / 1000),
      open,
      high,
      low,
      close,
      volume,
    });
  }
  return [...byTime.values()].sort((a, b) => a.time - b.time);
}

async function fetchKraken(
  instrument: string,
  interval: Interval,
  limit: number,
): Promise<Bar[]> {
  const minutes = Number(KRAKEN_INTERVALS[interval]);
  const nowMs = Date.now();
  const sinceSeconds = Math.max(Math.floor((nowMs - limit * minutes * 60_000) / 1000), 1);
  const url = new URL(`${KRAKEN_HOST}/0/public/OHLC`);
  url.searchParams.set("pair", instrument);
  url.searchParams.set("interval", String(minutes));
  url.searchParams.set("since", String(sinceSeconds));

  const response = await fetch(url, { signal: AbortSignal.timeout(12_000) });
  if (!response.ok) throw new Error(`Kraken HTTP ${response.status}`);
  const payload = (await response.json()) as {
    error?: unknown[];
    result?: Record<string, unknown[][]>;
  };
  if (Array.isArray(payload.error) && payload.error.length) {
    throw new Error(`Kraken ${String(payload.error[0])}`);
  }
  const rows = payload.result?.[instrument] ?? [];

  const byTime = new Map<number, Bar>();
  for (const row of rows) {
    if (!Array.isArray(row) || row.length < 6) continue;
    const openTime = Number(row[0]);
    const open = Number(row[1]);
    const high = Number(row[2]);
    const low = Number(row[3]);
    const close = Number(row[4]);
    const volume = Number(row[5]);
    if (nowMs < openTime + minutes * 60_000) continue;
    if (!open || !high || !low || !close) continue;
    byTime.set(openTime, { time: Math.floor(openTime / 1000), open, high, low, close, volume });
  }
  return [...byTime.values()].sort((a, b) => a.time - b.time);
}

async function fetchKucoin(
  instrument: string,
  interval: Interval,
  limit: number,
): Promise<Bar[]> {
  const url = new URL(`${KUCOIN_HOST}/api/v1/market/candles`);
  url.searchParams.set("symbol", instrument);
  url.searchParams.set("type", KUCOIN_TYPES[interval] ?? "1min");

  const response = await fetch(url, { signal: AbortSignal.timeout(12_000) });
  if (!response.ok) throw new Error(`KuCoin HTTP ${response.status}`);
  const payload = (await response.json()) as { code?: string; msg?: string; data?: unknown[][] };
  if (String(payload.code ?? "") !== "0") {
    throw new Error(`KuCoin ${payload.msg ?? payload.code ?? "error"}`);
  }
  const rows = payload.data ?? [];
  const minutes = KUCOIN_MINUTES[interval] ?? 60;
  const nowMs = Date.now();

  const byTime = new Map<number, Bar>();
  for (const row of rows) {
    if (!Array.isArray(row) || row.length < 6) continue;
    const openTime = Number(row[0]); // KuCoin time is in seconds
    const open = Number(row[1]);
    const close = Number(row[2]);
    const high = Number(row[3]);
    const low = Number(row[4]);
    const volume = Number(row[5]);
    if (nowMs < openTime * 1000 + minutes * 60_000) continue;
    if (!open || !high || !low || !close) continue;
    byTime.set(openTime, { time: Math.floor(openTime), open, high, low, close, volume });
  }
  return [...byTime.values()].sort((a, b) => a.time - b.time).slice(-Math.max(limit, 2));
}

async function fetchMexc(
  instrument: string,
  interval: Interval,
  limit: number,
): Promise<Bar[]> {
  const url = new URL(`${MEXC_HOST}/api/v3/klines`);
  url.searchParams.set("symbol", instrument);
  url.searchParams.set("interval", MEXC_INTERVALS[interval] ?? "1m");
  url.searchParams.set("limit", String(Math.min(Math.max(limit, 2), 500)));

  const response = await fetch(url, { signal: AbortSignal.timeout(12_000) });
  if (!response.ok) throw new Error(`MEXC HTTP ${response.status}`);
  const rows = (await response.json()) as unknown[][];
  const minutes = MEXC_MINUTES[interval] ?? 60;
  const nowMs = Date.now();

  const byTime = new Map<number, Bar>();
  for (const row of rows) {
    if (!Array.isArray(row) || row.length < 6) continue;
    const openTime = Number(row[0]);
    const open = Number(row[1]);
    const high = Number(row[2]);
    const low = Number(row[3]);
    const close = Number(row[4]);
    const volume = Number(row[5]);
    if (nowMs < openTime + minutes * 60_000) continue;
    if (!open || !high || !low || !close) continue;
    byTime.set(openTime, { time: Math.floor(openTime / 1000), open, high, low, close, volume });
  }
  return [...byTime.values()].sort((a, b) => a.time - b.time);
}

async function fetchHtx(
  instrument: string,
  interval: Interval,
  limit: number,
): Promise<Bar[]> {
  const url = new URL(`${HTX_HOST}/v1/market/history/kline`);
  url.searchParams.set("symbol", instrument);
  url.searchParams.set("period", HTX_PERIODS[interval] ?? "1min");
  url.searchParams.set("size", String(Math.min(Math.max(limit, 1), 2000)));

  const response = await fetch(url, { signal: AbortSignal.timeout(12_000) });
  if (!response.ok) throw new Error(`HTX HTTP ${response.status}`);
  const payload = (await response.json()) as { status?: string; msg?: string; data?: unknown[][] };
  if (String(payload.status ?? "") !== "ok") {
    throw new Error(`HTX ${payload.msg ?? payload.status ?? "error"}`);
  }
  const rows = payload.data ?? [];
  const minutes = HTX_MINUTES[interval] ?? 60;
  const nowMs = Date.now();

  const byTime = new Map<number, Bar>();
  for (const row of rows) {
    if (!Array.isArray(row) || row.length < 6) continue;
    const openTime = Number(row[0]);
    const open = Number(row[1]);
    const close = Number(row[2]);
    const high = Number(row[3]);
    const low = Number(row[4]);
    const volume = Number(row[5]);
    if (nowMs < openTime + minutes * 60_000) continue;
    if (!open || !high || !low || !close) continue;
    byTime.set(openTime, { time: Math.floor(openTime / 1000), open, high, low, close, volume });
  }
  return [...byTime.values()].sort((a, b) => a.time - b.time);
}

async function fetchBitget(
  instrument: string,
  interval: Interval,
  limit: number,
): Promise<Bar[]> {
  const url = new URL(`${BITGET_HOST}/api/v2/spot/market/candles`);
  url.searchParams.set("symbol", instrument);
  url.searchParams.set("granularity", BITGET_GRANULARITIES[interval] ?? "1min");
  url.searchParams.set("limit", String(Math.min(Math.max(limit, 2), 1000)));

  const response = await fetch(url, { signal: AbortSignal.timeout(12_000) });
  if (!response.ok) throw new Error(`Bitget HTTP ${response.status}`);
  const payload = (await response.json()) as { code?: string; msg?: string; data?: unknown[][] };
  const rows = Array.isArray(payload) ? (payload as unknown[][]) : (payload?.data ?? []);
  const minutes = BITGET_MINUTES[interval] ?? 60;
  const nowMs = Date.now();

  const byTime = new Map<number, Bar>();
  for (const row of rows) {
    if (!Array.isArray(row) || row.length < 6) continue;
    const openTime = Number(row[0]);
    const open = Number(row[1]);
    const high = Number(row[2]);
    const low = Number(row[3]);
    const close = Number(row[4]);
    const volume = Number(row[5]);
    if (nowMs < openTime + minutes * 60_000) continue;
    if (!open || !high || !low || !close) continue;
    byTime.set(openTime, { time: Math.floor(openTime / 1000), open, high, low, close, volume });
  }
  return [...byTime.values()].sort((a, b) => a.time - b.time);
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

  const bybitAttempt = async (ref: InstrumentRef): Promise<FetchResult | null> => {
    try {
      const bars = await fetchBybit(bybitInstrument(ref), interval, limit);
      return bars.length ? { bars, provider: "bybit" } : null;
    } catch (error) {
      errors.push(error);
      return null;
    }
  };

  const krakenAttempt = async (ref: InstrumentRef): Promise<FetchResult | null> => {
    try {
      const bars = await fetchKraken(krakenInstrument(ref), interval, limit);
      return bars.length ? { bars, provider: "kraken" } : null;
    } catch (error) {
      errors.push(error);
      return null;
    }
  };

  const kucoinAttempt = async (ref: InstrumentRef): Promise<FetchResult | null> => {
    try {
      const bars = await fetchKucoin(kucoinInstrument(ref), interval, limit);
      return bars.length ? { bars, provider: "kucoin" } : null;
    } catch (error) {
      errors.push(error);
      return null;
    }
  };

  const mexcAttempt = async (ref: InstrumentRef): Promise<FetchResult | null> => {
    try {
      const bars = await fetchMexc(mexcInstrument(ref), interval, limit);
      return bars.length ? { bars, provider: "mexc" } : null;
    } catch (error) {
      errors.push(error);
      return null;
    }
  };

  const htxAttempt = async (ref: InstrumentRef): Promise<FetchResult | null> => {
    try {
      const bars = await fetchHtx(htxInstrument(ref), interval, limit);
      return bars.length ? { bars, provider: "htx" } : null;
    } catch (error) {
      errors.push(error);
      return null;
    }
  };

  const bitgetAttempt = async (ref: InstrumentRef): Promise<FetchResult | null> => {
    try {
      const bars = await fetchBitget(bitgetInstrument(ref), interval, limit);
      return bars.length ? { bars, provider: "bitget" } : null;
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
      case "bybit":
        return bybitAttempt(ref);
      case "kraken":
        return krakenAttempt(ref);
      case "kucoin":
        return kucoinAttempt(ref);
      case "mexc":
        return mexcAttempt(ref);
      case "htx":
        return htxAttempt(ref);
      case "bitget":
        return bitgetAttempt(ref);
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
  bybit: "Bybit",
  kraken: "Kraken",
  kucoin: "KuCoin",
  mexc: "MEXC",
  htx: "HTX",
  bitget: "Bitget",
};
