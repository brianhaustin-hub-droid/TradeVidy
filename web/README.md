# TradeVidy Workstation (web)

The browser terminal for TradeVidy. One chart, one signal engine, one public
record.

## What it is

- **Charts** — [`openalgo-charts`](https://github.com/marketcalls/openalgo-charts)
  (Apache-2.0), used as a pinned npm dependency. 13 chart types, 113 indicators,
  90 drawing tools, replay and a trade layer are already in the library; this
  app does not reimplement any of them.
- **Market data** — a small adapter in `src/feed/marketFeed.ts` that normalises
  Binance (with the `data-api.binance.vision` mirror) and Coinbase Exchange to
  the chart's bar shape. No API keys.
- **Signals** — read-only from Supabase (`signals`, `performance`). The Python
  engine is the source of truth; the browser never computes a signal.
- **Track record** — every scored outcome is public, including losses.

## Run

```powershell
cd web
npm install
copy .env.example .env.local   # then fill in the two public Supabase values
npm run dev
```

Open <http://localhost:5173>.

Without `.env.local` the chart still works and the signal panel explains how to
enable signals.

## Build

```powershell
npm run build
```

Output goes to `web/dist/` and is a static site. It can be hosted on Cloudflare
Pages, Netlify, GitHub Pages or any static host — no server required.

## Notes

- The publishable Supabase key is safe in a browser because row-level security
  grants `select` only. Never put `SUPABASE_SECRET_KEY` in this app.
- Data is polled every 20 s for the forming candle. The chart keeps the user's
  viewport; only the last bar is replaced.
- This is research software. No order is ever placed.
