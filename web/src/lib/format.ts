/** Small formatting helpers shared by the workstation panels. */

export function formatPrice(value: number): string {
  if (!Number.isFinite(value)) return "—";
  if (value >= 1000) {
    return value.toLocaleString("en-US", {
      minimumFractionDigits: 2,
      maximumFractionDigits: 2,
    });
  }
  if (value >= 1) return value.toFixed(4);
  return value.toFixed(6);
}

export function formatPct(value: number | null): string {
  if (value === null || !Number.isFinite(value)) return "—";
  const sign = value > 0 ? "+" : "";
  return `${sign}${value.toFixed(2)}%`;
}

export function formatVolume(value: number | null): string {
  if (value === null || !Number.isFinite(value)) return "—";
  if (value >= 1_000_000_000) return `${(value / 1_000_000_000).toFixed(2)}B`;
  if (value >= 1_000_000) return `${(value / 1_000_000).toFixed(1)}M`;
  if (value >= 1_000) return `${(value / 1_000).toFixed(1)}K`;
  return value.toFixed(0);
}

export function formatClock(ms: number): string {
  return new Date(ms).toLocaleTimeString("en-GB", {
    hour: "2-digit",
    minute: "2-digit",
    timeZone: "UTC",
  });
}

export function formatUtc(ms: number): string {
  return `${new Date(ms).toISOString().slice(0, 16).replace("T", " ")} UTC`;
}

export function pctChange(last: number, previous: number): number | null {
  if (!Number.isFinite(last) || !Number.isFinite(previous) || previous === 0) {
    return null;
  }
  return ((last - previous) / previous) * 100;
}

export const VOTE_LABELS: Record<string, string> = {
  rsi: "RSI",
  stochrsi: "StochRSI",
  macd: "MACD",
  bollinger: "Bollinger",
  obv: "OBV",
};
