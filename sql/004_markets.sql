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
