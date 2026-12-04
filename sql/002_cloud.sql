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
