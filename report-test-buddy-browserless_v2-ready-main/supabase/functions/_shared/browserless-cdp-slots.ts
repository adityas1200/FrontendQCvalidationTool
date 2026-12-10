/**
 * Process-local CDP slot semaphore.
 * Size: CDP_SLOT_POOL_SIZE if set, else BROWSERLESS_CONCURRENT (default 3).
 * Brand-suite parity with zip withCdpLock: set CDP_SLOT_POOL_SIZE=1.
 * Used by browserless-cdp.ts so tests can exercise the pool without Playwright.
 */

export type CdpJobMeta = {
  scenario_id?: string | null;
  side?: "main" | "reference" | string | null;
  job_id?: string | null;
};

export class CdpSlotWaitTimeoutError extends Error {
  readonly code = "cdp_slot_wait_timeout" as const;
  constructor(message: string) {
    super(message);
    this.name = "CdpSlotWaitTimeoutError";
  }
}

export function isCdpSlotWaitTimeout(err: unknown): boolean {
  if (err instanceof CdpSlotWaitTimeoutError) return true;
  const code = (err as { code?: string })?.code;
  if (code === "cdp_slot_wait_timeout") return true;
  const msg = String((err as { message?: string })?.message || err || "");
  return /\bcdp_slot_wait_timeout\b/i.test(msg);
}

export function cdpSlotPoolSize(): number {
  const poolRaw = (Deno.env.get("CDP_SLOT_POOL_SIZE") || "").trim();
  if (poolRaw) {
    const n = Number(poolRaw);
    if (Number.isFinite(n) && n >= 1) return Math.min(10, Math.floor(n));
  }
  const raw = Deno.env.get("BROWSERLESS_CONCURRENT") || "3";
  const n = Number(raw);
  if (!Number.isFinite(n) || n < 1) return 3;
  return Math.min(10, Math.floor(n));
}

/** Queue wait before failing with cdp_slot_wait_timeout (default 120s). */
export function cdpSlotWaitMs(): number {
  const raw = Deno.env.get("CDP_SLOT_WAIT_MS") || "120000";
  const n = Number(raw);
  // Allow short values for tests; production should use >= 30s (default 120s).
  if (!Number.isFinite(n) || n < 50) return 120_000;
  return Math.min(600_000, Math.floor(n));
}

type Waiter = {
  resolve: (slot: number) => void;
  reject: (err: Error) => void;
  timer: number;
  meta: CdpJobMeta;
  enqueuedAt: number;
};

type SlotPool = {
  size: number;
  free: number[];
  waiters: Waiter[];
};

let pool: SlotPool | null = null;
/** When set (tests), ignore BROWSERLESS_CONCURRENT for pool sizing. */
let testSizeOverride: number | null = null;

function desiredPoolSize(): number {
  if (testSizeOverride != null) return testSizeOverride;
  return cdpSlotPoolSize();
}

function ensurePool(): SlotPool {
  const size = desiredPoolSize();
  if (!pool || pool.size !== size) {
    if (pool && (pool.waiters.length > 0 || pool.free.length < pool.size)) {
      return pool;
    }
    pool = {
      size,
      free: Array.from({ length: size }, (_, i) => i + 1),
      waiters: [],
    };
  }
  return pool;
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

export function resetCdpSlotPoolForTests(size?: number): void {
  if (size != null && Number.isFinite(size) && size >= 1) {
    testSizeOverride = Math.min(10, Math.floor(size));
  } else {
    testSizeOverride = null;
  }
  const n = desiredPoolSize();
  pool = {
    size: n,
    free: Array.from({ length: n }, (_, i) => i + 1),
    waiters: [],
  };
}

export function cdpSlotPoolSnapshotForTests(): { size: number; free: number[]; waiterCount: number } {
  const p = ensurePool();
  return { size: p.size, free: [...p.free], waiterCount: p.waiters.length };
}

export function acquireCdpSlot(meta: CdpJobMeta = {}): Promise<number> {
  const p = ensurePool();
  if (p.free.length > 0) {
    const slot = p.free.shift()!;
    cdpLog("cdp_slot_acquired", meta, { slot, waited_ms: 0, free_after: p.free.length });
    return Promise.resolve(slot);
  }

  const waitMs = cdpSlotWaitMs();
  cdpLog("cdp_slot_wait", meta, {
    wait_timeout_ms: waitMs,
    free: p.free.length,
    waiter_count: p.waiters.length + 1,
  });

  return new Promise<number>((resolve, reject) => {
    const enqueuedAt = Date.now();
    const waiter: Waiter = {
      resolve: (slot) => {
        const waited = Date.now() - enqueuedAt;
        cdpLog("cdp_slot_acquired", meta, {
          slot,
          waited_ms: waited,
          free_after: p.free.length,
        });
        resolve(slot);
      },
      reject,
      timer: 0,
      meta,
      enqueuedAt,
    };
    waiter.timer = setTimeout(() => {
      const idx = p.waiters.indexOf(waiter);
      if (idx >= 0) p.waiters.splice(idx, 1);
      const waited = Date.now() - enqueuedAt;
      cdpLog("cdp_slot_wait_timeout", meta, {
        waited_ms: waited,
        wait_timeout_ms: waitMs,
        free: p.free.length,
      });
      reject(
        new CdpSlotWaitTimeoutError(
          `cdp_slot_wait_timeout: no CDP slot free within ${waitMs}ms ` +
            `(scenario=${meta.scenario_id || "?"} side=${meta.side || "?"})`,
        ),
      );
    }, waitMs) as unknown as number;
    p.waiters.push(waiter);
  });
}

export function releaseCdpSlot(slot: number, meta: CdpJobMeta = {}): void {
  const p = ensurePool();
  if (!Number.isFinite(slot) || slot < 1 || slot > p.size) {
    cdpLog("cdp_slot_release_ignored", meta, { slot, reason: "invalid_slot" });
    return;
  }
  if (p.free.includes(slot)) {
    cdpLog("cdp_slot_release_ignored", meta, { slot, reason: "already_free" });
    return;
  }

  const next = p.waiters.shift();
  if (next) {
    clearTimeout(next.timer);
    next.resolve(slot);
    cdpLog("cdp_slot_released", meta, {
      slot,
      handed_to_waiter: true,
      free_after: p.free.length,
      waiter_count: p.waiters.length,
    });
    return;
  }

  p.free.push(slot);
  p.free.sort((a, b) => a - b);
  cdpLog("cdp_slot_released", meta, {
    slot,
    handed_to_waiter: false,
    free_after: p.free.length,
  });
}
