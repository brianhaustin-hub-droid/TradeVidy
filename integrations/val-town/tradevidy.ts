// Val Town trigger (free tier, TypeScript, no server).
//
// 1. Create a new Val at https://val.town
// 2. Paste this code and replace the two constants
// 3. Add an hourly interval trigger in the Val's settings
//
// Val Town cron is best-effort. The dispatch function dedupes the bucket.

const DISPATCH_URL = "https://YOUR_PROJECT_REF.supabase.co/functions/v1/dispatch";
const TRIGGER_TOKEN = "PASTE_TRIGGER_TOKEN_HERE";

export default async function (_interval: Interval) {
  const response = await fetch(DISPATCH_URL, {
    method: "POST",
    headers: {
      "content-type": "application/json",
      "x-trigger-token": TRIGGER_TOKEN,
    },
    body: JSON.stringify({ provider: "val-town" }),
  });
  const text = await response.text();
  console.log(response.status, text);
  return { status: response.status, body: text };
}
