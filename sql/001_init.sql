-- TradeVidy Supabase schema (MVP)
-- Run this in the Supabase SQL Editor.
--
-- Security model:
-- - candles, signals, alerts, performance: public read via RLS policies.
-- - subscribers, engine_checkpoints: service-role only.
-- - The Python engine uses the service-role key and bypasses RLS.
-- - Never expose the service-role key in a browser or Cloudflare Pages build.

-- gen_random_uuid() is built into PostgreSQL 13+ (Supabase runs 15+).

-- ---------------------------------------------------------------------------
-- Candles
-- ---------------------------------------------------------------------------
create table if not exists public.candles (
    symbol text not null,
    timeframe text not null,
    timestamp bigint not null,
    open double precision not null,
    high double precision not null,
    low double precision not null,
    close double precision not null,
    volume double precision not null,
    quote_volume double precision,
    is_closed boolean not null default true,
    source text not null default 'binance',
    fetched_at timestamptz not null default now(),
    primary key (symbol, timeframe, timestamp)
);

create index if not exists idx_candles_symbol_tf_ts
    on public.candles (symbol, timeframe, timestamp);

-- ---------------------------------------------------------------------------
-- Signals
-- ---------------------------------------------------------------------------
create table if not exists public.signals (
    id text primary key,
    symbol text not null,
    timeframe text not null,
    candle_ts bigint not null,
    close double precision not null,
    score integer not null,
    signal text not null check (signal in ('LONG', 'SHORT', 'NONE')),
    votes jsonb not null default '{}'::jsonb,
    consensus_mode text not null,
    is_high_confidence boolean generated always as (signal in ('LONG', 'SHORT')) stored,
    created_at timestamptz not null default now(),
    unique (symbol, timeframe, candle_ts, consensus_mode)
);

create index if not exists idx_signals_created_at
    on public.signals (created_at desc);

-- ---------------------------------------------------------------------------
-- Alerts
-- ---------------------------------------------------------------------------
create table if not exists public.alerts (
    id text primary key,
    signal_id text not null references public.signals (id) on delete cascade,
    channel text not null default 'telegram',
    status text not null check (status in ('sent', 'failed', 'skipped')),
    error text,
    sent_at timestamptz,
    created_at timestamptz not null default now(),
    unique (signal_id, channel)
);

-- ---------------------------------------------------------------------------
-- Performance (fixed-horizon research outcome; no fees/slippage)
-- ---------------------------------------------------------------------------
create table if not exists public.performance (
    signal_id text primary key references public.signals (id) on delete cascade,
    outcome text not null check (outcome in ('WIN', 'LOSS', 'FLAT')),
    exit_ts bigint not null,
    exit_price double precision not null,
    return_pct double precision not null,
    evaluated_at timestamptz not null default now()
);

-- ---------------------------------------------------------------------------
-- Engine checkpoints (service-role only)
-- ---------------------------------------------------------------------------
create table if not exists public.engine_checkpoints (
    symbol text not null,
    timeframe text not null,
    last_ts bigint not null,
    updated_at timestamptz not null default now(),
    primary key (symbol, timeframe)
);

-- ---------------------------------------------------------------------------
-- Subscribers (service-role only until onboarding Edge Function exists)
-- ---------------------------------------------------------------------------
create table if not exists public.subscribers (
    id uuid primary key default gen_random_uuid(),
    email text not null unique,
    telegram_chat_id text,
    risk_ack boolean not null default false,
    tier text not null default 'free' check (tier in ('free', 'premium')),
    created_at timestamptz not null default now()
);

-- ---------------------------------------------------------------------------
-- Row Level Security
-- ---------------------------------------------------------------------------
alter table public.candles enable row level security;
alter table public.signals enable row level security;
alter table public.alerts enable row level security;
alter table public.performance enable row level security;
alter table public.engine_checkpoints enable row level security;
alter table public.subscribers enable row level security;

drop policy if exists "public read candles" on public.candles;
create policy "public read candles"
    on public.candles for select
    using (true);

drop policy if exists "public read signals" on public.signals;
create policy "public read signals"
    on public.signals for select
    using (true);

drop policy if exists "public read alerts" on public.alerts;
create policy "public read alerts"
    on public.alerts for select
    using (true);

drop policy if exists "public read performance" on public.performance;
create policy "public read performance"
    on public.performance for select
    using (true);

-- No policies for subscribers or engine_checkpoints.
-- The service role bypasses RLS; anon/authenticated cannot read or write them.

-- ---------------------------------------------------------------------------
-- Grants
-- ---------------------------------------------------------------------------
grant select on public.candles to anon, authenticated;
grant select on public.signals to anon, authenticated;
grant select on public.alerts to anon, authenticated;
grant select on public.performance to anon, authenticated;

grant all on public.candles to service_role;
grant all on public.signals to service_role;
grant all on public.alerts to service_role;
grant all on public.performance to service_role;
grant all on public.engine_checkpoints to service_role;
grant all on public.subscribers to service_role;

comment on table public.candles is 'Closed OHLCV candles from public exchange APIs.';
comment on table public.signals is 'Consensus signals, one row per symbol/timeframe/closed candle/mode.';
comment on table public.performance is 'Simple fixed-horizon outcome tracking; not proof of profitability.';
