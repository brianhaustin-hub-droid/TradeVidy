// TradeVidy Cloudflare Worker dispatcher
//
// Cloudflare Cron Triggers are free (5 per Worker) and independent of GitHub,
// Supabase pg_cron, and every other scheduler. Each cron run calls the
// Supabase dispatch function, which dedupes the candle bucket and forwards to
// the best available executor.
//
// If the dispatch function itself is unreachable, this Worker falls back to
// calling the GitHub Actions API directly.
//
// Deploy:
//   cd cloudflare/dispatcher
//   npm install
//   npx wrangler secret put DISPATCH_URL
//   npx wrangler secret put TRIGGER_TOKEN
//   npx wrangler secret put GITHUB_TOKEN      # optional fallback
//   npx wrangler secret put GITHUB_REPO       # optional fallback, owner/repo
//   npx wrangler deploy

interface Env {
  DISPATCH_URL: string;
  TRIGGER_TOKEN: string;
  GITHUB_TOKEN?: string;
  GITHUB_REPO?: string;
  GITHUB_WORKFLOW?: string;
  GITHUB_REF?: string;
  DEFAULT_TIMEFRAME?: string;
}

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json", "cache-control": "no-store" },
  });
}

async function callDispatch(env: Env, provider: string): Promise<Response> {
  if (!env.DISPATCH_URL || !env.TRIGGER_TOKEN) {
    return json({ ok: false, detail: "DISPATCH_URL / TRIGGER_TOKEN missing" }, 500);
  }
  return fetch(env.DISPATCH_URL, {
    method: "POST",
    headers: {
      "content-type": "application/json",
      "x-trigger-token": env.TRIGGER_TOKEN,
      "user-agent": "tradevidy-cloudflare",
    },
    body: JSON.stringify({
      provider,
      timeframe: env.DEFAULT_TIMEFRAME ?? "1h",
      executor: "auto",
    }),
  });
}

async function callGithub(env: Env, provider: string): Promise<Response> {
  if (!env.GITHUB_TOKEN || !env.GITHUB_REPO) {
    return json({ ok: false, detail: "github fallback not configured" }, 500);
  }
  const workflow = env.GITHUB_WORKFLOW ?? "engine.yml";
  const ref = env.GITHUB_REF ?? "main";
  const response = await fetch(
    `https://api.github.com/repos/${env.GITHUB_REPO}/actions/workflows/${workflow}/dispatches`,
    {
      method: "POST",
      headers: {
        Authorization: `Bearer ${env.GITHUB_TOKEN}`,
        Accept: "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "tradevidy-cloudflare",
        "content-type": "application/json",
      },
      body: JSON.stringify({ ref, inputs: { reason: provider } }),
    },
  );
  return json({ ok: response.ok, status: response.status }, response.ok ? 200 : 502);
}

async function trigger(env: Env, provider: string): Promise<unknown> {
  try {
    const response = await callDispatch(env, provider);
    const text = await response.text();
    if (response.ok) {
      return { via: "dispatch", status: response.status, body: text };
    }
    const fallback = await callGithub(env, provider);
    return {
      via: "github-fallback",
      dispatchStatus: response.status,
      dispatchBody: text.slice(0, 300),
      fallbackStatus: fallback.status,
    };
  } catch (error) {
    try {
      const fallback = await callGithub(env, provider);
      return { via: "github-fallback", error: String(error), fallbackStatus: fallback.status };
    } catch (inner) {
      return { via: "none", error: String(error), fallbackError: String(inner) };
    }
  }
}

export default {
  async scheduled(
    _controller: ScheduledController,
    env: Env,
    ctx: ExecutionContext,
  ): Promise<void> {
    ctx.waitUntil(trigger(env, "cloudflare-cron").then((result) => {
      console.log("cron trigger", JSON.stringify(result));
    }));
  },

  async fetch(request: Request, env: Env): Promise<Response> {
    const url = new URL(request.url);

    if (url.pathname === "/health") {
      return json({
        ok: true,
        service: "tradevidy-cloudflare-dispatcher",
        time: new Date().toISOString(),
      });
    }

    if (url.pathname === "/trigger" && request.method === "POST") {
      if ((request.headers.get("x-trigger-token") ?? "") !== env.TRIGGER_TOKEN) {
        return json({ error: "unauthorized" }, 401);
      }
      return json(await trigger(env, "cloudflare-manual"));
    }

    return json({
      service: "tradevidy-cloudflare-dispatcher",
      endpoints: ["GET /health", "POST /trigger"],
      note: "Cron triggers run automatically; /trigger is for manual tests.",
    });
  },
};
