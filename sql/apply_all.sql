-- TradeVidy complete schema (001 + 002 + 004).
-- Paste this whole file into the Supabase SQL Editor and run it once.
-- Safe to re-run: every statement is idempotent.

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


-- TradeVidy cloud / multi-platform redundancy schema
-- Run this in the Supabase SQL Editor AFTER sql/001_init.sql.
--
-- Why this exists:
--   Many free platforms can schedule the engine (GitHub Actions, Cloudflare
--   Workers, Supabase pg_cron, cron-job.org, Google Apps Script, QStash,
--   Oracle VM, Cloud Run, Lambda...). They all fire at the same hour.
--   This schema makes those extra triggers harmless:
--
--     * engine_lock       -> only one executor may run at a time
--     * engine_runs       -> audit log + heartbeat for watchdogs
--     * dispatch_claims   -> only one trigger dispatches per candle bucket
--     * provider_events   -> which platform fired / failed, for failover
--
-- All tables are service-role only (RLS on, no policies). The anon and
-- publishable keys cannot read or write them.

-- gen_random_uuid() is built into PostgreSQL 13+ (Supabase runs 15+).

-- ---------------------------------------------------------------------------
-- Single-row distributed lock + heartbeat
-- ---------------------------------------------------------------------------
create table if not exists public.engine_lock (
    id text primary key default 'global',
    owner text,
    platform text,
    locked_until timestamptz,
    last_run_at timestamptz,
    last_status text,
    last_detail text,
    last_candle_ts bigint,
    updated_at timestamptz not null default now()
);

-- Existing installs: add the column without dropping data.
alter table public.engine_lock
    add column if not exists last_candle_ts bigint;

insert into public.engine_lock (id)
values ('global')
on conflict (id) do nothing;

-- ---------------------------------------------------------------------------
-- One row per engine execution attempt
-- ---------------------------------------------------------------------------
create table if not exists public.engine_runs (
    id uuid primary key default gen_random_uuid(),
    run_key text not null unique,
    platform text not null,
    owner text not null,
    timeframe text not null,
    started_at timestamptz not null default now(),
    finished_at timestamptz,
    status text not null default 'running'
        check (status in ('running', 'success', 'skipped', 'failed')),
    signals integer not null default 0,
    detail text
);

create index if not exists idx_engine_runs_started_at
    on public.engine_runs (started_at desc);

-- ---------------------------------------------------------------------------
-- Dispatch dedupe: one claim per candle bucket
-- ---------------------------------------------------------------------------
create table if not exists public.dispatch_claims (
    bucket text primary key,
    bucket_start timestamptz,
    claimed_by text not null,
    claimed_at timestamptz not null default now(),
    expires_at timestamptz not null
);

-- ---------------------------------------------------------------------------
-- Provider / executor telemetry
-- ---------------------------------------------------------------------------
create table if not exists public.provider_events (
    id bigserial primary key,
    provider text not null,
    event text not null,
    bucket text,
    status text not null,
    detail text,
    created_at timestamptz not null default now()
);

create index if not exists idx_provider_events_created_at
    on public.provider_events (created_at desc);

-- ---------------------------------------------------------------------------
-- Functions
-- ---------------------------------------------------------------------------

-- Try to become the single active executor.
-- Re-entrant for the same owner; takes over an expired lock.
create or replace function public.claim_engine_lock(
    p_owner text,
    p_platform text,
    p_ttl_seconds integer default 1800
)
returns boolean
language plpgsql
security definer
set search_path = public
as $$
declare
    v_rows integer;
begin
    insert into public.engine_lock (id)
    values ('global')
    on conflict (id) do nothing;

    update public.engine_lock as l
       set owner = p_owner,
           platform = p_platform,
           locked_until = now() + make_interval(secs => greatest(p_ttl_seconds, 60)),
           updated_at = now()
     where l.id = 'global'
       and (
            l.locked_until is null
            or l.locked_until < now()
            or l.owner = p_owner
       );

    get diagnostics v_rows = row_count;
    return v_rows > 0;
end;
$$;

-- Release the lock and write the heartbeat + audit row.
-- Dropped first because the argument list changed (last_candle_ts was added).
drop function if exists public.finish_engine_run(text, text, text, text, integer, text);

create or replace function public.finish_engine_run(
    p_owner text,
    p_platform text,
    p_timeframe text,
    p_status text,
    p_signals integer default 0,
    p_detail text default null,
    p_candle_ts bigint default null
)
returns void
language plpgsql
security definer
set search_path = public
as $$
begin
    update public.engine_lock
       set locked_until = now(),
           last_run_at = now(),
           last_status = p_status,
           last_detail = p_detail,
           last_candle_ts = coalesce(p_candle_ts, last_candle_ts),
           updated_at = now()
     where id = 'global'
       and owner = p_owner;

    insert into public.engine_runs (
        run_key, platform, owner, timeframe, status, signals, detail, finished_at
    )
    values (
        p_owner, p_platform, p_owner, p_timeframe, p_status,
        coalesce(p_signals, 0), p_detail, now()
    )
    on conflict (run_key) do update
       set status = excluded.status,
           signals = excluded.signals,
           detail = excluded.detail,
           finished_at = now();
end;
$$;

-- Claim one dispatch per candle bucket. Returns true only for the winner.
create or replace function public.claim_dispatch(
    p_bucket text,
    p_provider text,
    p_ttl_seconds integer default 600,
    p_bucket_start timestamptz default null
)
returns boolean
language plpgsql
security definer
set search_path = public
as $$
declare
    v_rows integer;
begin
    insert into public.dispatch_claims as c (
        bucket, bucket_start, claimed_by, expires_at
    )
    values (
        p_bucket,
        coalesce(p_bucket_start, now()),
        p_provider,
        now() + make_interval(secs => greatest(p_ttl_seconds, 60))
    )
    on conflict (bucket) do update
       set claimed_by = excluded.claimed_by,
           bucket_start = excluded.bucket_start,
           claimed_at = now(),
           expires_at = excluded.expires_at
     where c.expires_at < now();

    get diagnostics v_rows = row_count;
    return v_rows > 0;
end;
$$;

-- Let another platform retry after a total dispatch failure.
create or replace function public.release_dispatch(p_bucket text)
returns void
language sql
security definer
set search_path = public
as $$
    delete from public.dispatch_claims where bucket = p_bucket;
$$;

-- Compact health payload for the dispatch Edge Function.
create or replace function public.get_engine_health()
returns jsonb
language sql
security definer
set search_path = public
as $$
    select coalesce(to_jsonb(l), '{}'::jsonb)
      from public.engine_lock l
     where l.id = 'global';
$$;

-- ---------------------------------------------------------------------------
-- Row Level Security: service role only
-- ---------------------------------------------------------------------------
alter table public.engine_lock enable row level security;
alter table public.engine_runs enable row level security;
alter table public.dispatch_claims enable row level security;
alter table public.provider_events enable row level security;

-- No policies on purpose. service_role bypasses RLS; everyone else is denied.
revoke all on public.engine_lock from anon, authenticated;
revoke all on public.engine_runs from anon, authenticated;
revoke all on public.dispatch_claims from anon, authenticated;
revoke all on public.provider_events from anon, authenticated;

grant all on public.engine_lock to service_role;
grant all on public.engine_runs to service_role;
grant all on public.dispatch_claims to service_role;
grant all on public.provider_events to service_role;
grant usage, select on sequence public.provider_events_id_seq to service_role;

revoke all on function public.claim_engine_lock(text, text, integer) from public, anon, authenticated;
revoke all on function public.finish_engine_run(text, text, text, text, integer, text, bigint) from public, anon, authenticated;
revoke all on function public.claim_dispatch(text, text, integer, timestamptz) from public, anon, authenticated;
revoke all on function public.release_dispatch(text) from public, anon, authenticated;
revoke all on function public.get_engine_health() from public, anon, authenticated;

grant execute on function public.claim_engine_lock(text, text, integer) to service_role;
grant execute on function public.finish_engine_run(text, text, text, text, integer, text, bigint) to service_role;
grant execute on function public.claim_dispatch(text, text, integer, timestamptz) to service_role;
grant execute on function public.release_dispatch(text) to service_role;
grant execute on function public.get_engine_health() to service_role;

comment on table public.engine_lock is 'Single-row lock + heartbeat shared by every TradeVidy executor.';
comment on table public.engine_runs is 'Audit log of engine executions across all hosting platforms.';
comment on table public.dispatch_claims is 'Deduplicates trigger calls so only one platform dispatches per candle.';
comment on table public.provider_events is 'Scheduler/executor telemetry used for failover decisions.';


-- TradeVidy dynamic market universe (004)
-- Run AFTER sql/001_init.sql and sql/002_cloud.sql.
--
-- This migration is additive. Existing candles and signals are copied into the
-- new identity keys; no row is deleted and no performance value is rewritten.
--
-- Identity:
--   (exchange, market_type, instrument_id)
--
-- A display symbol such as BTC/USDT is NOT unique across exchanges. The same
-- pair on Binance and OKX is two markets; BTC/USD is not a substitute for
-- BTC/USDT.

-- ---------------------------------------------------------------------------
-- Market registry
-- ---------------------------------------------------------------------------
create table if not exists public.markets (
    id text primary key,
    exchange text not null,
    market_type text not null default 'spot',
    instrument_id text not null,
    base text not null,
    quote text not null,
    symbol text not null,
    status text not null default 'active',
    price_precision integer,
    quantity_precision integer,
    min_notional double precision,
    tick_size double precision,
    last_price double precision,
    volume_24h double precision,
    quote_volume_24h double precision,
    spread_bps double precision,
    is_eligible boolean not null default false,
    ineligible_reason text,
    first_seen timestamptz not null default now(),
    last_seen timestamptz not null default now(),
    updated_at timestamptz not null default now()
);

create index if not exists idx_markets_eligible
    on public.markets (is_eligible, quote_volume_24h desc);
create index if not exists idx_markets_exchange
    on public.markets (exchange, status);
create index if not exists idx_markets_symbol
    on public.markets (symbol);

alter table public.markets enable row level security;

drop policy if exists "public read markets" on public.markets;
create policy "public read markets"
    on public.markets for select
    using (true);

grant select on public.markets to anon, authenticated;
grant all on public.markets to service_role;

comment on table public.markets is
    'Discovered spot markets with exchange-specific instrument ids.';

-- ---------------------------------------------------------------------------
-- Candles: add identity, backfill, replace the primary key
-- ---------------------------------------------------------------------------
alter table public.candles
    add column if not exists exchange text not null default 'binance';
alter table public.candles
    add column if not exists market_type text not null default 'spot';
alter table public.candles
    add column if not exists instrument_id text not null default '';

update public.candles
   set instrument_id = replace(symbol, '/', '')
 where instrument_id = '';

alter table public.candles drop constraint if exists candles_market_pkey;
alter table public.candles drop constraint if exists candles_pkey;
alter table public.candles
    add constraint candles_market_pkey
    primary key (exchange, market_type, instrument_id, timeframe, timestamp);

-- ---------------------------------------------------------------------------
-- Signals: add identity, backfill, replace the uniqueness rule
-- ---------------------------------------------------------------------------
alter table public.signals
    add column if not exists exchange text not null default 'binance';
alter table public.signals
    add column if not exists market_type text not null default 'spot';
alter table public.signals
    add column if not exists instrument_id text not null default '';
alter table public.signals
    add column if not exists base text not null default '';
alter table public.signals
    add column if not exists quote text not null default '';

update public.signals
   set instrument_id = replace(symbol, '/', '')
 where instrument_id = '';

update public.signals
   set base = split_part(symbol, '/', 1)
 where base = '';

update public.signals
   set quote = split_part(symbol, '/', 2)
 where quote = '';

-- Drop the legacy 4-column uniqueness rule, whatever its generated name is.
do $$
declare
    v_name text;
begin
    for v_name in
        select con.conname
          from pg_constraint con
          join pg_class rel on rel.oid = con.conrelid
          join pg_namespace nsp on nsp.oid = rel.relnamespace
         where nsp.nspname = 'public'
           and rel.relname = 'signals'
           and con.contype = 'u'
           and (
                select array_agg(att.attname order by att.attname)
                  from unnest(con.conkey) as k(attnum)
                  join pg_attribute att
                    on att.attrelid = con.conrelid
                   and att.attnum = k.attnum
           ) = array['candle_ts', 'consensus_mode', 'symbol', 'timeframe']
    loop
        execute format('alter table public.signals drop constraint %I', v_name);
    end loop;
end;
$$;

alter table public.signals drop constraint if exists signals_market_candle_key;
alter table public.signals
    add constraint signals_market_candle_key
    unique (exchange, market_type, instrument_id, timeframe, candle_ts, consensus_mode);

-- ---------------------------------------------------------------------------
-- Performance by asset / exchange / timeframe / strategy
-- ---------------------------------------------------------------------------
create or replace view public.performance_by_market
with (security_invoker = true) as
select
    s.exchange,
    s.market_type,
    s.symbol,
    s.base,
    s.quote,
    s.timeframe,
    s.consensus_mode as strategy,
    count(*) as scored,
    count(*) filter (where p.outcome = 'WIN') as wins,
    count(*) filter (where p.outcome = 'LOSS') as losses,
    count(*) filter (where p.outcome = 'FLAT') as flat,
    avg(p.return_pct) as avg_return_pct,
    sum(p.return_pct) as total_return_pct
from public.performance p
join public.signals s on s.id = p.signal_id
group by
    s.exchange, s.market_type, s.symbol, s.base, s.quote,
    s.timeframe, s.consensus_mode;

grant select on public.performance_by_market to anon, authenticated;

comment on view public.performance_by_market is
    'Aggregated outcomes split by asset, exchange, timeframe and strategy.';

