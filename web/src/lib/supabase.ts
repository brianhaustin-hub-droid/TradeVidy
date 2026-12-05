/**
 * Read-only Supabase access for the workstation.
 *
 * RLS grants `select` on signals/performance to the anon role, so the browser
 * uses the publishable key and can never write. The engine keeps the
 * service-role key server-side.
 */

import { SUPABASE_ANON_KEY, SUPABASE_URL, signalsEnabled } from "./config";

export type SignalSide = "LONG" | "SHORT" | "NONE";

export interface SignalRow {
  id: string;
  symbol: string;
  timeframe: string;
  candle_ts: number;
  close: number;
  score: number;
  signal: SignalSide;
  votes: Record<string, number>;
  consensus_mode: string;
  exchange?: string;
  market_type?: string;
  instrument_id?: string;
  base?: string;
  quote?: string;
  created_at: string;
}

export interface PerformanceRow {
  signal_id: string;
  outcome: "WIN" | "LOSS" | "FLAT";
  exit_ts: number;
  exit_price: number;
  return_pct: number;
  evaluated_at: string;
}

export async function selectRows<T>(
  table: string,
  query: string,
): Promise<T[]> {
  if (!signalsEnabled) return [];

  const response = await fetch(`${SUPABASE_URL}/rest/v1/${table}?${query}`, {
    headers: {
      apikey: SUPABASE_ANON_KEY,
      Authorization: `Bearer ${SUPABASE_ANON_KEY}`,
      Accept: "application/json",
    },
    signal: AbortSignal.timeout(10_000),
  });

  if (!response.ok) {
    throw new Error(`Supabase ${table} HTTP ${response.status}`);
  }
  return (await response.json()) as T[];
}

function select<T>(table: string, query: string): Promise<T[]> {
  return selectRows<T>(table, query);
}

const SIGNAL_COLUMNS =
  "id,symbol,timeframe,candle_ts,close,score,signal,votes,consensus_mode,exchange,market_type,instrument_id,base,quote,created_at";
const LEGACY_SIGNAL_COLUMNS =
  "id,symbol,timeframe,candle_ts,close,score,signal,votes,consensus_mode,created_at";

export async function fetchSignals(timeframe: string): Promise<SignalRow[]> {
  const base = {
    timeframe: `eq.${timeframe}`,
    order: "candle_ts.desc",
    limit: "1000",
  };
  const query = new URLSearchParams({ select: SIGNAL_COLUMNS, ...base });
  try {
    return await select<SignalRow>("signals", query.toString());
  } catch {
    // A deployment that has not run sql/004_markets.sql yet still renders:
    // legacy rows are attributed to Binance spot by the caller.
    const legacy = new URLSearchParams({
      select: LEGACY_SIGNAL_COLUMNS,
      ...base,
    });
    return select<SignalRow>("signals", legacy.toString());
  }
}

export function fetchPerformance(): Promise<PerformanceRow[]> {
  const query = new URLSearchParams({
    select: "signal_id,outcome,exit_ts,exit_price,return_pct,evaluated_at",
    order: "evaluated_at.desc",
    limit: "300",
  });
  return select<PerformanceRow>("performance", query.toString());
}

export interface PerformanceSummary {
  wins: number;
  losses: number;
  flat: number;
  scored: number;
  winRate: number | null;
  avgReturn: number | null;
}

export function summarise(rows: PerformanceRow[]): PerformanceSummary {
  const wins = rows.filter((r) => r.outcome === "WIN").length;
  const losses = rows.filter((r) => r.outcome === "LOSS").length;
  const flat = rows.filter((r) => r.outcome === "FLAT").length;
  const scored = wins + losses + flat;
  return {
    wins,
    losses,
    flat,
    scored,
    winRate: scored ? (wins / scored) * 100 : null,
    avgReturn: scored
      ? rows.reduce((sum, r) => sum + r.return_pct, 0) / scored
      : null,
  };
}

/** Newest signal per symbol, preserving the order of `symbols`. */
export function latestBySymbol(
  rows: SignalRow[],
  symbols: readonly string[],
): Map<string, SignalRow> {
  const map = new Map<string, SignalRow>();
  for (const row of rows) {
    if (!map.has(row.symbol)) map.set(row.symbol, row);
  }
  return new Map(
    symbols.filter((s) => map.has(s)).map((s) => [s, map.get(s)!]),
  );
}
