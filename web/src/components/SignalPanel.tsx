import {
  VOTE_LABELS,
  formatPct,
  formatPrice,
  formatUtc,
} from "../lib/format";
import type {
  PerformanceRow,
  PerformanceSummary,
  SignalRow,
} from "../lib/supabase";

interface Props {
  signal?: SignalRow;
  summary: PerformanceSummary;
  recent: PerformanceRow[];
  symbolFor: (signalId: string) => string;
}

const VOTE_ICON: Record<number, string> = { 1: "▲", 0: "•", [-1]: "▼" };
const VOTE_CLASS: Record<number, string> = { 1: "up", 0: "flat", [-1]: "down" };

export function SignalPanel({ signal, summary, recent, symbolFor }: Props) {
  return (
    <aside className="panel side" aria-label="Signal intelligence">
      <div className="panel-title">
        <span>Signal intelligence</span>
        <span className="muted">5 votes</span>
      </div>

      {signal ? (
        <div className={`signal-card side-${signal.signal.toLowerCase()}`}>
          <div className="signal-head">
            <span className={`pill pill-${signal.signal.toLowerCase()}`}>
              {signal.signal}
            </span>
            <span className="signal-score">
              {signal.score > 0 ? "+" : ""}
              {signal.score}
              <small>/5</small>
            </span>
          </div>
          <div className="signal-meta">
            <b>{signal.symbol}</b> · {signal.timeframe} · {signal.consensus_mode}
          </div>
          <dl className="kv">
            <div>
              <dt>Candle</dt>
              <dd>{formatUtc(signal.candle_ts)}</dd>
            </div>
            <div>
              <dt>Close</dt>
              <dd>{formatPrice(signal.close)}</dd>
            </div>
          </dl>
          <div className="votes">
            {Object.entries(VOTE_LABELS).map(([key, label]) => {
              const value = signal.votes[key] ?? 0;
              return (
                <span
                  key={key}
                  className={`vote ${VOTE_CLASS[value] ?? "flat"}`}
                  title={`${label}: ${value}`}
                >
                  <i>{VOTE_ICON[value] ?? "•"}</i>
                  {label}
                </span>
              );
            })}
          </div>
        </div>
      ) : (
        <div className="signal-empty">
          No closed-candle signal yet for this market and timeframe. The engine
          evaluates every hour and stores each decision.
        </div>
      )}

      <div className="divider" />

      <div className="panel-title tight">
        <span>Public track record</span>
        <span className="muted">{summary.scored} scored</span>
      </div>
      <div className="stats">
        <div>
          <span className="stat-label">Win rate</span>
          <span className="stat-value">
            {summary.winRate === null ? "—" : `${summary.winRate.toFixed(0)}%`}
          </span>
        </div>
        <div>
          <span className="stat-label">Avg return</span>
          <span
            className={`stat-value ${
              (summary.avgReturn ?? 0) < 0 ? "down" : "up"
            }`}
          >
            {formatPct(summary.avgReturn)}
          </span>
        </div>
        <div>
          <span className="stat-label">W / L</span>
          <span className="stat-value">
            {summary.wins} / {summary.losses}
          </span>
        </div>
      </div>

      <ul className="recent">
        {recent.length === 0 ? (
          <li className="muted small">
            Outcomes are scored four candles after each signal.
          </li>
        ) : (
          recent.map((row) => (
            <li key={row.signal_id}>
              <span className="recent-sym">{symbolFor(row.signal_id)}</span>
              <span className={`tag tag-${row.outcome.toLowerCase()}`}>
                {row.outcome}
              </span>
              <span className={`recent-ret ${row.return_pct < 0 ? "down" : "up"}`}>
                {formatPct(row.return_pct)}
              </span>
            </li>
          ))
        )}
      </ul>

      <p className="disclaimer-note">
        Rules-based research, not financial advice. Past outcomes do not
        guarantee future results.
      </p>
    </aside>
  );
}
