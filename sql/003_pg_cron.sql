-- Optional: schedule the dispatch Edge Function with Supabase pg_cron + pg_net.
--
-- This keeps the whole scheduler inside Supabase: no GitHub, no Cloudflare,
-- no external cron. It is another independent clock in the redundancy set.
--
-- Run in the Supabase SQL Editor AFTER sql/002_cloud.sql.
-- Replace YOUR_PROJECT_REF below, then run the two Vault statements once.
--
-- pg_cron/pg_net are best-effort. Check responses with:
--   select * from net._http_response order by created desc limit 5;

create extension if not exists pg_cron;
create extension if not exists pg_net;

-- Store the trigger token in Vault instead of hard-coding it in cron.job.
-- Run once (replace the value):
--   select vault.create_secret('PASTE_TRIGGER_TOKEN', 'tradevidy_trigger_token');
-- If it already exists:
--   select vault.update_secret(
--     (select id from vault.secrets where name = 'tradevidy_trigger_token'),
--     'PASTE_TRIGGER_TOKEN'
--   );

select cron.unschedule('tradevidy-dispatch')
where exists (select 1 from cron.job where jobname = 'tradevidy-dispatch');

select cron.schedule(
  'tradevidy-dispatch',
  '17 * * * *',
  $$
    select net.http_post(
      url := 'https://YOUR_PROJECT_REF.supabase.co/functions/v1/dispatch',
      headers := jsonb_build_object(
        'Content-Type', 'application/json',
        'x-trigger-token', (
          select decrypted_secret
          from vault.decrypted_secrets
          where name = 'tradevidy_trigger_token'
        )
      ),
      body := '{"provider":"supabase-pg-cron"}'::jsonb,
      timeout_milliseconds := 30000
    );
  $$
);
