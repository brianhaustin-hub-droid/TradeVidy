// TradeVidy dispatch Edge Function (Supabase / Deno)
//
// One public endpoint that every trigger-only platform calls:
//   Cloudflare Worker cron, Google Apps Script, cron-job.org, Upstash QStash,
//   Supabase pg_cron, manual CLI...
//
// Responsibilities:
//   1. Verify the shared trigger token.
//   2. Claim the current candle bucket so only one dispatch happens per hour.
//   3. Dispatch to the first healthy executor:
//        a. GitHub Actions workflow_dispatch
//        b. generic executor webhooks (Cloud Run, Oracle VM, Render, Fly, Lambda...)
//   4. Record what happened in provider_events for failover visibility.
//
// Deploy:
//   supabase functions deploy dispatch --no-verify-jwt
//
// Required secrets (supabase secrets set ...):
//   TRIGGER_TOKEN       long random string shared with every scheduler
//   GITHUB_TOKEN        fine-grained PAT with Actions: write on the repo
//   GITHUB_REPO         owner/repo
//   GITHUB_WORKFLOW     engine.yml (default)
//   GITHUB_REF          main (default)
//   EXECUTOR_WEBHOOKS   JSON array, e.g.
//                       [{"name":"oracle-vm","url":"https://vm.example.com/run","token":"..."}]
//   DEFAULT_TIMEFRAME   1h (default)

const env = (name: string, fallback = ""): string =>
  Deno.env.get(name)?.trim() || fallback;

const SUPABASE_URL = env("SUPABASE_URL").replace(/\/$/, "");
const SERVICE_KEY = env("SUPABASE_SERVICE_ROLE_KEY") || env("SUPABASE_SECRET_KEY");
const TRIGGER_TOKEN = env("TRIGGER_TOKEN");
const GITHUB_TOKEN = env("GITHUB_TOKEN");
const GITHUB_REPO = env("GITHUB_REPO");
const GITHUB_WORKFLOW = env("GITHUB_WORKFLOW", "engine.yml");
const GITHUB_REF = env("GITHUB_REF", "main");
const DEFAULT_TIMEFRAME = env("DEFAULT_TIMEFRAME", "1h");

interface Executor {
  name: string;
  url: string;
  token?: string;
}

interface Attempt {
  provider: string;
  ok: boolean;
  status?: number;
  detail?: string;
}

const TF_MS: Record<string, number> = {
  "1m": 60_000,
  "5m": 5 * 60_000,
  "15m": 15 * 60_000,
  "30m": 30 * 60_000,
  "1h": 60 * 60_000,
  "4h": 4 * 60 * 60_000,
  "1d": 24 * 60 * 60_000,
};

function executors(): Executor[] {
  const raw = env("EXECUTOR_WEBHOOKS", "[]");
  try {
    const parsed = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    return parsed
      .filter((item) => item && typeof item.url === "string")
      .map((item) => ({
        name: String(item.name ?? "webhook"),
        url: String(item.url),
        token: item.token ? String(item.token) : undefined,
      }));
  } catch {
    console.error("EXECUTOR_WEBHOOKS is not valid JSON");
    return [];
  }
}

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json", "cache-control": "no-store" },
  });
}

function serviceHeaders(): Record<string, string> {
  return {
    apikey: SERVICE_KEY,
    Authorization: `Bearer ${SERVICE_KEY}`,
    "content-type": "application/json",
  };
}

async function rpc(fn: string, body: Record<string, unknown>): Promise<unknown> {
  const response = await fetch(`${SUPABASE_URL}/rest/v1/rpc/${fn}`, {
    method: "POST",
    headers: serviceHeaders(),
    body: JSON.stringify(body),
  });
  const text = await response.text();
  if (!response.ok) {
    throw new Error(`rpc ${fn} -> ${response.status}: ${text.slice(0, 200)}`);
  }
  return text ? JSON.parse(text) : true;
}

async function record(
  provider: string,
  event: string,
  status: string,
  bucket: string | null,
  detail: string,
): Promise<void> {
  try {
    await fetch(`${SUPABASE_URL}/rest/v1/provider_events`, {
      method: "POST",
      headers: { ...serviceHeaders(), Prefer: "return=minimal" },
      body: JSON.stringify([
        {
          provider,
          event,
          status,
          bucket,
          detail: detail.slice(0, 1000) || null,
        },
      ]),
    });
  } catch (error) {
    console.error("provider_events insert failed", error);
  }
}

async function dispatchGithub(provider: string): Promise<Attempt> {
  if (!GITHUB_TOKEN || !GITHUB_REPO) {
    return { provider: "github", ok: false, detail: "github not configured" };
  }
  try {
    const response = await fetch(
      `https://api.github.com/repos/${GITHUB_REPO}/actions/workflows/${GITHUB_WORKFLOW}/dispatches`,
      {
        method: "POST",
        headers: {
          Authorization: `Bearer ${GITHUB_TOKEN}`,
          Accept: "application/vnd.github+json",
          "X-GitHub-Api-Version": "2022-11-28",
          "User-Agent": "tradevidy-dispatch",
          "content-type": "application/json",
        },
        body: JSON.stringify({ ref: GITHUB_REF, inputs: { reason: provider } }),
      },
    );
    return {
      provider: "github",
      ok: response.ok,
      status: response.status,
      detail: response.ok ? "" : (await response.text()).slice(0, 200),
    };
  } catch (error) {
    return { provider: "github", ok: false, detail: String(error) };
  }
}

async function dispatchWebhook(
  executor: Executor,
  provider: string,
  bucket: string,
): Promise<Attempt> {
  try {
    const response = await fetch(executor.url, {
      method: "POST",
      headers: {
        "content-type": "application/json",
        "x-trigger-token": executor.token ?? TRIGGER_TOKEN,
        "user-agent": "tradevidy-dispatch",
      },
      body: JSON.stringify({
        provider,
        bucket,
        timeframe: DEFAULT_TIMEFRAME,
        reason: "dispatch",
      }),
    });
    return {
      provider: executor.name,
      ok: response.ok,
      status: response.status,
      detail: response.ok ? "" : (await response.text()).slice(0, 200),
    };
  } catch (error) {
    return { provider: executor.name, ok: false, detail: String(error) };
  }
}

async function health(): Promise<Response> {
  try {
    const lock = await rpc("get_engine_health", {});
    return json({ ok: true, lock });
  } catch (error) {
    return json({ ok: false, error: String(error) }, 500);
  }
}

// True when the most recent successful run already processed the latest
// closed candle. Keeps redundant triggers from burning runner minutes.
async function alreadyCovered(
  bucketStart: number,
  interval: number,
): Promise<boolean> {
  try {
    const lock = (await rpc("get_engine_health", {})) as Record<string, unknown> | null;
    if (!lock || lock.last_status !== "success") return false;
    const covered = Number(lock.last_candle_ts ?? 0);
    const expected = bucketStart - interval;
    return Number.isFinite(covered) && covered >= expected;
  } catch {
    return false;
  }
}

Deno.serve(async (request: Request): Promise<Response> => {
  const url = new URL(request.url);

  if (request.method === "GET" && url.pathname.endsWith("/health")) {
    return await health();
  }

  if (request.method !== "POST") {
    return json({ error: "method not allowed" }, 405);
  }

  if (!TRIGGER_TOKEN) {
    return json({ error: "TRIGGER_TOKEN is not configured" }, 500);
  }
  if ((request.headers.get("x-trigger-token") ?? "") !== TRIGGER_TOKEN) {
    return json({ error: "unauthorized" }, 401);
  }
  if (!SERVICE_KEY) {
    return json({ error: "service key is not configured" }, 500);
  }

  const body = await request.json().catch(() => ({})) as Record<string, unknown>;
  const provider = String(body.provider ?? "unknown").slice(0, 60);
  const timeframe = String(body.timeframe ?? DEFAULT_TIMEFRAME);
  const interval = TF_MS[timeframe] ?? TF_MS["1h"];
  const force = body.force === true;
  const mode = String(body.executor ?? "auto");

  const bucketStart = Math.floor(Date.now() / interval) * interval;
  const bucket = `${timeframe}:${bucketStart}`;

  if (!force && await alreadyCovered(bucketStart, interval)) {
    await record(provider, "dispatch", "fresh", bucket, "candle already covered");
    return json({ status: "fresh", bucket });
  }

  if (!force) {
    try {
      const claimed = await rpc("claim_dispatch", {
        p_bucket: bucket,
        p_provider: provider,
        p_ttl_seconds: 600,
        p_bucket_start: new Date(bucketStart).toISOString(),
      });
      if (claimed !== true) {
        await record(provider, "dispatch", "duplicate", bucket, "bucket already claimed");
        return json({ status: "duplicate", bucket });
      }
    } catch (error) {
      await record(provider, "dispatch", "failed", bucket, String(error));
      return json({ status: "failed", bucket, error: String(error) }, 500);
    }
  }

  const attempts: Attempt[] = [];

  if (mode !== "webhook") {
    const attempt = await dispatchGithub(provider);
    attempts.push(attempt);
    await record(provider, "dispatch", attempt.ok ? "accepted" : "failed", bucket,
      `github: ${attempt.detail ?? attempt.status ?? ""}`);
  }

  if (mode !== "github") {
    for (const executor of executors()) {
      if (attempts.some((item) => item.ok)) break;
      const attempt = await dispatchWebhook(executor, provider, bucket);
      attempts.push(attempt);
      await record(provider, "dispatch", attempt.ok ? "accepted" : "failed", bucket,
        `${executor.name}: ${attempt.detail ?? attempt.status ?? ""}`);
    }
  }

  const ok = attempts.some((item) => item.ok);
  if (!ok && !force) {
    try {
      await rpc("release_dispatch", { p_bucket: bucket });
    } catch (error) {
      console.error("release_dispatch failed", error);
    }
  }

  return json(
    { status: ok ? "dispatched" : "failed", bucket, attempts },
    ok ? 200 : 502,
  );
});
