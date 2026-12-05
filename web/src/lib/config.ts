/**
 * Runtime configuration for the workstation.
 *
 * Only public values belong here. The Supabase publishable key is designed for
 * browsers and is protected by row-level security; the service-role key must
 * never be used in this app.
 */

export const PAIRS = [
  "BTC/USDT",
  "ETH/USDT",
  "SOL/USDT",
  "LINK/USDT",
  "AVAX/USDT",
] as const;

export type Pair = (typeof PAIRS)[number];

export const INTERVALS = ["1m", "5m", "15m", "1h", "4h", "1d"] as const;
export type Interval = (typeof INTERVALS)[number];

export const DEFAULT_PAIR: Pair = "BTC/USDT";
export const DEFAULT_INTERVAL: Interval = "1h";

export const SUPABASE_URL = (import.meta.env.VITE_SUPABASE_URL ?? "").replace(
  /\/+$/,
  "",
);
export const SUPABASE_ANON_KEY = import.meta.env.VITE_SUPABASE_ANON_KEY ?? "";

export const signalsEnabled = Boolean(SUPABASE_URL && SUPABASE_ANON_KEY);

/** Seconds in one bar of each interval. */
export const INTERVAL_SECONDS: Record<Interval, number> = {
  "1m": 60,
  "5m": 300,
  "15m": 900,
  "1h": 3600,
  "4h": 14_400,
  "1d": 86_400,
};
