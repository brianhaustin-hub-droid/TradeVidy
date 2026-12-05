import { useEffect, useRef, useState } from "react";
import {
  createChart,
  darkTheme,
  type Bar,
  type Chart,
  type SeriesApi,
  type SeriesMarker,
} from "openalgo-charts";
import "openalgo-charts/indicators";

import { fetchBars, instrumentFor, type Provider } from "../feed/marketFeed";
import type { Interval } from "../lib/config";
import { pctChange } from "../lib/format";
import { EXCHANGE_LABEL, type MarketRow } from "../lib/markets";
import type { SignalRow } from "../lib/supabase";

export interface MarketStatus {
  price: number | null;
  change: number | null;
  provider: Provider | null;
  loading: boolean;
  error: string | null;
}

interface Props {
  market: MarketRow;
  interval: Interval;
  signals: SignalRow[];
  onStatus: (status: MarketStatus) => void;
}

const theme = {
  ...darkTheme,
  background: "#0b0e13",
  grid: "#161d29",
  paneSeparator: "#1b2230",
  axisText: "#7d8899",
  axisLine: "#1b2230",
  crosshair: "#3a465c",
  upColor: "#26a69a",
  downColor: "#ef5350",
  wickUpColor: "#26a69a",
  wickDownColor: "#ef5350",
};

function sameMarket(row: SignalRow, market: MarketRow): boolean {
  if (row.symbol !== market.symbol) return false;
  const exchange = row.exchange ?? "binance";
  const instrument = row.instrument_id ?? row.symbol.replace("/", "");
  return exchange === market.exchange && instrument === market.instrument_id;
}

function buildMarkers(
  signals: SignalRow[],
  market: MarketRow,
  interval: string,
): SeriesMarker[] {
  return signals
    .filter(
      (row) =>
        row.timeframe === interval &&
        row.signal !== "NONE" &&
        sameMarket(row, market),
    )
    .slice(0, 60)
    .map((row) => ({
      time: Math.floor(row.candle_ts / 1000),
      position: row.signal === "LONG" ? "belowBar" : "aboveBar",
      shape: row.signal === "LONG" ? "arrowUp" : "arrowDown",
      size: "small",
      color: row.signal === "LONG" ? "#26a69a" : "#ef5350",
      text: `${row.signal} ${row.score > 0 ? "+" : ""}${row.score}`,
    }));
}

export function ChartPanel({ market, interval, signals, onStatus }: Props) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const chartRef = useRef<Chart | null>(null);
  const candlesRef = useRef<SeriesApi | null>(null);
  const volumeRef = useRef<SeriesApi | null>(null);
  const markersRef = useRef<ReturnType<SeriesApi["createMarkers"]> | null>(null);
  const barsRef = useRef<Bar[]>([]);
  const signalsRef = useRef(signals);
  const marketRef = useRef(market);
  const [error, setError] = useState<string | null>(null);

  signalsRef.current = signals;
  marketRef.current = market;

  // Create the chart once. The library owns pan/zoom/resize from here.
  useEffect(() => {
    const container = containerRef.current;
    if (!container) return;

    const chart = createChart(container, {
      theme,
      timeScale: { rightOffset: 6, barSpacing: 8 },
      crosshairMode: "magnet",
    });

    const candles = chart.addSeries("candlestick", {
      style: {
        upColor: "#26a69a",
        downColor: "#ef5350",
        borderUpColor: "#26a69a",
        borderDownColor: "#ef5350",
        wickUpColor: "#26a69a",
        wickDownColor: "#ef5350",
      },
    });

    const volume = chart.addSeries("histogram", {
      paneIndex: 1,
      priceFormat: { type: "volume" },
      style: { color: "#26324a" },
    });

    chart.addIndicator("bollinger");
    chart.addIndicator("rsi");
    chart.addIndicator("macd");

    const markers = candles.createMarkers(() => barsRef.current);

    chartRef.current = chart;
    candlesRef.current = candles;
    volumeRef.current = volume;
    markersRef.current = markers;

    return () => {
      chart.destroy();
      chartRef.current = null;
      candlesRef.current = null;
      volumeRef.current = null;
      markersRef.current = null;
    };
  }, []);

  // Load history when the market or timeframe changes.
  useEffect(() => {
    let cancelled = false;

    const load = async () => {
      onStatus({
        price: null,
        change: null,
        provider: null,
        loading: true,
        error: null,
      });
      setError(null);

      try {
        const { bars, provider } = await fetchBars(
          instrumentFor(market),
          interval,
          700,
        );
        if (cancelled) return;

        barsRef.current = bars;
        candlesRef.current?.setData(bars);
        volumeRef.current?.setData(
          bars.map((bar) => ({
            time: bar.time,
            value: bar.volume ?? 0,
            color: bar.close >= bar.open ? "#1d5c50" : "#5e2730",
          })),
        );
        markersRef.current?.setMarkers(
          buildMarkers(signalsRef.current, marketRef.current, interval),
        );
        chartRef.current?.fitContent();

        const last = bars[bars.length - 1];
        const previous = bars[bars.length - 2];
        onStatus({
          price: last?.close ?? null,
          change: last && previous ? pctChange(last.close, previous.close) : null,
          provider,
          loading: false,
          error: null,
        });
      } catch (err) {
        if (cancelled) return;
        const message = err instanceof Error ? err.message : "Data unavailable";
        setError(message);
        onStatus({
          price: null,
          change: null,
          provider: null,
          loading: false,
          error: message,
        });
      }
    };

    void load();
    return () => {
      cancelled = true;
    };
  }, [market.id, interval, onStatus]);

  // Refresh the forming candle without resetting the user's viewport.
  useEffect(() => {
    let cancelled = false;

    const tick = async () => {
      try {
        const { bars } = await fetchBars(
          instrumentFor(marketRef.current),
          interval,
          3,
        );
        if (cancelled || !bars.length) return;

        const last = bars[bars.length - 1];
        const previous = bars[bars.length - 2];
        candlesRef.current?.update(last);
        volumeRef.current?.update({
          time: last.time,
          value: last.volume ?? 0,
          color: last.close >= last.open ? "#1d5c50" : "#5e2730",
        });
        onStatus({
          price: last.close,
          change: previous ? pctChange(last.close, previous.close) : null,
          provider: null,
          loading: false,
          error: null,
        });
      } catch {
        // A failed poll is not worth tearing down a working chart.
      }
    };

    const timer = window.setInterval(() => void tick(), 20_000);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [interval, onStatus]);

  // Signals arrive asynchronously; redraw the markers without reloading bars.
  useEffect(() => {
    markersRef.current?.setMarkers(
      buildMarkers(signals, market, interval),
    );
  }, [signals, market, interval]);

  return (
    <div className="chart-wrap">
      <div ref={containerRef} className="chart-canvas" />
      {error ? (
        <div className="chart-error" role="status">
          <strong>Market data unavailable</strong>
          <span>{error}</span>
        </div>
      ) : null}
      <div className="chart-source">
        {EXCHANGE_LABEL[market.exchange] ?? market.exchange} · equivalent
        fallbacks only · UTC
      </div>
    </div>
  );
}
