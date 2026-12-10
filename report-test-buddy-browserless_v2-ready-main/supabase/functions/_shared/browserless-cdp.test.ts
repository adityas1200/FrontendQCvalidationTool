// Deno tests for CDP slot pool (no Playwright / Browserless).
import {
  acquireCdpSlot,
  cdpSlotPoolSize,
  cdpSlotPoolSnapshotForTests,
  CdpSlotWaitTimeoutError,
  isCdpSlotWaitTimeout,
  releaseCdpSlot,
  resetCdpSlotPoolForTests,
} from "./browserless-cdp-slots.ts";

function assert(cond: unknown, msg = "assertion failed"): asserts cond {
  if (!cond) throw new Error(msg);
}
function assertEquals(a: unknown, b: unknown, msg?: string) {
  if (a !== b) throw new Error(msg || `expected ${Deno.inspect(b)}, got ${Deno.inspect(a)}`);
}

Deno.test("slot pool grants up to size concurrent slots", async () => {
  resetCdpSlotPoolForTests(2);
  const a = await acquireCdpSlot({ scenario_id: "s1", side: "main" });
  const b = await acquireCdpSlot({ scenario_id: "s2", side: "main" });
  assertEquals(new Set([a, b]).size, 2);
  const snap = cdpSlotPoolSnapshotForTests();
  assertEquals(snap.free.length, 0);
  assertEquals(snap.waiterCount, 0);
  releaseCdpSlot(a, { scenario_id: "s1", side: "main" });
  releaseCdpSlot(b, { scenario_id: "s2", side: "main" });
  assertEquals(cdpSlotPoolSnapshotForTests().free.length, 2);
});

Deno.test("slot pool queues then grants after release", async () => {
  resetCdpSlotPoolForTests(1);
  const first = await acquireCdpSlot({ scenario_id: "s1", side: "main" });
  assertEquals(first, 1);

  let gotSecond = 0;
  const pending = acquireCdpSlot({ scenario_id: "s1", side: "reference" }).then((slot) => {
    gotSecond = slot;
    return slot;
  });

  await new Promise((r) => setTimeout(r, 20));
  assertEquals(cdpSlotPoolSnapshotForTests().waiterCount, 1);

  releaseCdpSlot(first, { scenario_id: "s1", side: "main" });
  const second = await pending;
  assertEquals(second, 1);
  assertEquals(gotSecond, 1);
  releaseCdpSlot(second, { scenario_id: "s1", side: "reference" });
  assertEquals(cdpSlotPoolSnapshotForTests().free.length, 1);
});

Deno.test("slot wait timeout rejects with cdp_slot_wait_timeout and releases later holders", async () => {
  Deno.env.set("CDP_SLOT_WAIT_MS", "80");
  try {
    resetCdpSlotPoolForTests(1);
    const held = await acquireCdpSlot({ scenario_id: "hold", side: "main" });
    let err: unknown = null;
    try {
      await acquireCdpSlot({ scenario_id: "wait", side: "reference" });
    } catch (e) {
      err = e;
    }
    assert(isCdpSlotWaitTimeout(err), "expected slot wait timeout");
    assert(err instanceof CdpSlotWaitTimeoutError);
    assertEquals(cdpSlotPoolSnapshotForTests().waiterCount, 0);

    releaseCdpSlot(held, { scenario_id: "hold", side: "main" });
    assertEquals(cdpSlotPoolSnapshotForTests().free.length, 1);

    const again = await acquireCdpSlot({ scenario_id: "after", side: "main" });
    releaseCdpSlot(again, { scenario_id: "after", side: "main" });
  } finally {
    Deno.env.delete("CDP_SLOT_WAIT_MS");
    resetCdpSlotPoolForTests(3);
  }
});

Deno.test("release in finally pattern always frees slot on error", async () => {
  resetCdpSlotPoolForTests(1);
  const slot = await acquireCdpSlot({ scenario_id: "err", side: "main" });
  try {
    throw new Error("script_failed");
  } catch {
    // expected
  } finally {
    releaseCdpSlot(slot, { scenario_id: "err", side: "main" });
  }
  assertEquals(cdpSlotPoolSnapshotForTests().free.length, 1);
});

Deno.test("CDP_SLOT_POOL_SIZE overrides BROWSERLESS_CONCURRENT for pool size", () => {
  const prevPool = Deno.env.get("CDP_SLOT_POOL_SIZE");
  const prevConc = Deno.env.get("BROWSERLESS_CONCURRENT");
  try {
    Deno.env.set("BROWSERLESS_CONCURRENT", "5");
    Deno.env.set("CDP_SLOT_POOL_SIZE", "1");
    resetCdpSlotPoolForTests();
    assertEquals(cdpSlotPoolSize(), 1);
    assertEquals(cdpSlotPoolSnapshotForTests().size, 1);
  } finally {
    if (prevPool == null) Deno.env.delete("CDP_SLOT_POOL_SIZE");
    else Deno.env.set("CDP_SLOT_POOL_SIZE", prevPool);
    if (prevConc == null) Deno.env.delete("BROWSERLESS_CONCURRENT");
    else Deno.env.set("BROWSERLESS_CONCURRENT", prevConc);
    resetCdpSlotPoolForTests(3);
  }
});
