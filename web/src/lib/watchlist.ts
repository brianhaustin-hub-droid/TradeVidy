import type { MarketRow } from "./markets";

/**
 * Watchlist persistence.
 *
 * Only market ids are stored, never prices: the registry is the source of
 * truth and an id is stable across renames of the display symbol.
 */

const STORAGE_KEY = "tradevidy.watchlist.v1";

export function loadWatchlist(): string[] {
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY);
    if (!raw) return [];
    const parsed: unknown = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    return parsed.filter((value): value is string => typeof value === "string");
  } catch {
    return [];
  }
}

export function saveWatchlist(ids: string[]): void {
  try {
    window.localStorage.setItem(STORAGE_KEY, JSON.stringify(ids));
  } catch {
    // Private browsing or a full quota must not break the workstation.
  }
}

/** Resolve ids to rows, preserving the user's order and dropping delisted. */
export function resolveWatchlist(
  markets: MarketRow[],
  ids: string[],
): MarketRow[] {
  const byId = new Map(markets.map((market) => [market.id, market]));
  return ids
    .map((id) => byId.get(id))
    .filter((market): market is MarketRow => Boolean(market));
}
