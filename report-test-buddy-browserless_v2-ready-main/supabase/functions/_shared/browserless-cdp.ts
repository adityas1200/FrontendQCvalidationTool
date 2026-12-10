/**
 * Headless runs over Browserless CDP (isolated Playwright context) instead of
 * POST /chromium/function. Matches the headed local-chrome execution model.
 *
 * Concurrency: process-local slot pool sized to CDP_SLOT_POOL_SIZE
 * (fallback BROWSERLESS_CONCURRENT). Set CDP_SLOT_POOL_SIZE=1 for zip-like
 * one-job-at-a-time CDP (withCdpLock parity).
 * Each job acquires a slot, connectOverCDP, creates a fresh browser.newContext()
 * (never contexts()[0] / pages()[0]), runs, then always releases the slot.
 */

import {
  adaptPageForBrowserless,
  loadPlaywrightCore,
  runWrappedOnPage,
} from "./local-headed-chrome.ts";
import {
  acquireCdpSlot,
  type CdpJobMeta,
  releaseCdpSlot,
} from "./browserless-cdp-slots.ts";

export type { CdpJobMeta } from "./browserless-cdp-slots.ts";
export {
  CdpSlotWaitTimeoutError,
  cdpSlotPoolSize,
  cdpSlotPoolSnapshotForTests,
  cdpSlotWaitMs,
  isCdpSlotWaitTimeout,
  resetCdpSlotPoolForTests,
} from "./browserless-cdp-slots.ts";

export type BrowserlessCdpOpts = {
  wrappedCode: string;
  baseUrl: string;
  token: string;
  launchArgs: string[];
  viewport: { width: number; height: number; deviceScaleFactor?: number };
  timeoutMs?: number;
  meta?: CdpJobMeta;
};

function toWsBase(httpBase: string): string {
  const u = new URL(httpBase);
  u.protocol = u.protocol === "https:" ? "wss:" : "ws:";
  return u.origin;
}

/** Browserless OSS CDP endpoint that supports connectOverCDP + newContext. */
export function buildBrowserlessCdpEndpoint(baseUrl: string, token: string, launchArgs: string[]): string {
  const ws = toWsBase(baseUrl);
  const params = new URLSearchParams();
  params.set("token", token);
  if (launchArgs.length) {
    params.set("launch", JSON.stringify({ args: launchArgs }));
  }
  return `${ws}/?${params.toString()}`;
}

function cdpLog(event: string, meta: CdpJobMeta, extra: Record<string, unknown> = {}) {
  const payload = {
    event,
    scenario_id: meta.scenario_id ?? null,
    side: meta.side ?? null,
    job_id: meta.job_id ?? null,
    ...extra,
  };
  console.log(`browserless-cdp: ${event} ${JSON.stringify(payload)}`);
}

async function runWrappedViaBrowserlessCdpUnlocked(opts: BrowserlessCdpOpts): Promise<{
  extracted: any;
  screenshot_b64: string | null;
  live_url: string | null;
  provider: string;
  mode: "headless";
}> {
  const meta = opts.meta || {};
  const pw = await loadPlaywrightCore();
  const endpoint = buildBrowserlessCdpEndpoint(opts.baseUrl, opts.token, opts.launchArgs);
  const budget = Math.max(60_000, Number(opts.timeoutMs || 600_000));

  let browser: any = null;
  let context: any = null;
  let page: any = null;
  try {
    browser = await Promise.race([
      pw.chromium.connectOverCDP(endpoint),
      new Promise((_, rej) =>
        setTimeout(
          () => rej(new Error(`CDP connect timeout after ${Math.min(budget, 30_000)}ms`)),
          Math.min(budget, 30_000),
        )
      ),
    ]);

    // Isolation: never reuse contexts()[0] / pages()[0].
    context = await browser.newContext({
      viewport: {
        width: opts.viewport.width,
        height: opts.viewport.height,
      },
      ignoreHTTPSErrors: true,
    });
    cdpLog("cdp_context_open", meta, {});
    page = await context.newPage();
    const data = await runWrappedOnPage(adaptPageForBrowserless(page), opts.wrappedCode);
    const screenshot_b64 = data?.screenshot || null;
    if (data && typeof data === "object") delete (data as any).screenshot;
    return {
      extracted: data,
      screenshot_b64,
      live_url: null,
      provider: "browserless-cdp",
      mode: "headless",
    };
  } finally {
    if (page) {
      try { await page.close(); } catch { /* ignore */ }
    }
    if (context) {
      try { await context.close(); } catch { /* ignore */ }
      cdpLog("cdp_context_close", meta, {});
    }
    if (browser) {
      try { await browser.close(); } catch { /* ignore */ }
    }
  }
}

export async function runOneShotBrowserlessCdp(opts: BrowserlessCdpOpts): Promise<{
  extracted: any;
  screenshot_b64: string | null;
  live_url: string | null;
  provider: string;
  mode: "headless";
}> {
  const meta = opts.meta || {};
  const slot = await acquireCdpSlot(meta);
  try {
    return await runWrappedViaBrowserlessCdpUnlocked(opts);
  } finally {
    releaseCdpSlot(slot, meta);
  }
}
