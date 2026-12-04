/**
 * TradeVidy trigger for Google Apps Script (free, no server).
 *
 * Setup:
 *   1. script.google.com -> New project
 *   2. Paste this file, set DISPATCH_URL and TRIGGER_TOKEN below
 *   3. Run installHourlyTrigger() once and authorize it
 *
 * Apps Script time-driven triggers are free but best-effort. The Supabase
 * dispatch function dedupes the candle bucket, so overlapping triggers are safe.
 */

const DISPATCH_URL = 'https://YOUR_PROJECT_REF.supabase.co/functions/v1/dispatch';
const TRIGGER_TOKEN = 'PASTE_TRIGGER_TOKEN_HERE';

function triggerTradeVidy() {
  const response = UrlFetchApp.fetch(DISPATCH_URL, {
    method: 'post',
    contentType: 'application/json',
    headers: { 'x-trigger-token': TRIGGER_TOKEN },
    payload: JSON.stringify({ provider: 'google-apps-script' }),
    muteHttpExceptions: true,
  });
  console.log(response.getResponseCode(), response.getContentText());
}

function installHourlyTrigger() {
  ScriptApp.getProjectTriggers().forEach(function (trigger) {
    if (trigger.getHandlerFunction() === 'triggerTradeVidy') {
      ScriptApp.deleteTrigger(trigger);
    }
  });
  ScriptApp.newTrigger('triggerTradeVidy')
    .timeBased()
    .everyHours(1)
    .create();
  console.log('Installed hourly TradeVidy trigger');
}

function removeTriggers() {
  ScriptApp.getProjectTriggers().forEach(function (trigger) {
    if (trigger.getHandlerFunction() === 'triggerTradeVidy') {
      ScriptApp.deleteTrigger(trigger);
    }
  });
}
