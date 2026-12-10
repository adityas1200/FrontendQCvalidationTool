// Deno tests without remote imports (corp proxy breaks deno.land TLS).
import { dbBackend, isRdsBackend, timingSafeEqualString } from "./db-backend.ts";

function assert(cond: unknown, msg = "assertion failed"): asserts cond {
  if (!cond) throw new Error(msg);
}

Deno.test("timingSafeEqualString: equal strings", () => {
  assert(timingSafeEqualString("abc", "abc"));
  assert(timingSafeEqualString("", ""));
});

Deno.test("timingSafeEqualString: unequal strings", () => {
  assert(!timingSafeEqualString("abc", "abd"));
  assert(!timingSafeEqualString("abc", "ab"));
  assert(!timingSafeEqualString("ab", "abc"));
  assert(!timingSafeEqualString("abc", ""));
});

Deno.test("isRdsBackend: only exact rds (case-insensitive trim)", () => {
  const prev = Deno.env.get("DB_BACKEND");
  try {
    Deno.env.delete("DB_BACKEND");
    assert(dbBackend() === "");
    assert(!isRdsBackend());

    Deno.env.set("DB_BACKEND", "");
    assert(!isRdsBackend());

    Deno.env.set("DB_BACKEND", "supabase");
    assert(!isRdsBackend());

    Deno.env.set("DB_BACKEND", "RDS");
    assert(isRdsBackend());

    Deno.env.set("DB_BACKEND", "  rds  ");
    assert(isRdsBackend());
  } finally {
    if (prev === undefined) Deno.env.delete("DB_BACKEND");
    else Deno.env.set("DB_BACKEND", prev);
  }
});
