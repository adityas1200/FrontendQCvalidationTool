import { resolveSuiteAuthMode } from "./suite-auth-mode.ts";

function assertEquals(a: unknown, b: unknown, msg?: string) {
  if (a !== b) throw new Error(msg || `expected ${Deno.inspect(b)}, got ${Deno.inspect(a)}`);
}

Deno.test("resolveSuiteAuthMode defaults to zip", () => {
  const prev = Deno.env.get("SUITE_AUTH_MODE");
  Deno.env.delete("SUITE_AUTH_MODE");
  try {
    assertEquals(resolveSuiteAuthMode(null), "zip");
    assertEquals(resolveSuiteAuthMode({}), "zip");
  } finally {
    if (prev == null) Deno.env.delete("SUITE_AUTH_MODE");
    else Deno.env.set("SUITE_AUTH_MODE", prev);
  }
});

Deno.test("resolveSuiteAuthMode body overrides env", () => {
  const prev = Deno.env.get("SUITE_AUTH_MODE");
  Deno.env.set("SUITE_AUTH_MODE", "zip");
  try {
    assertEquals(resolveSuiteAuthMode({ suite_auth_mode: "current" }), "current");
    assertEquals(resolveSuiteAuthMode({ suite_auth_mode: "ZIP" }), "zip");
  } finally {
    if (prev == null) Deno.env.delete("SUITE_AUTH_MODE");
    else Deno.env.set("SUITE_AUTH_MODE", prev);
  }
});

Deno.test("resolveSuiteAuthMode env current when body absent", () => {
  const prev = Deno.env.get("SUITE_AUTH_MODE");
  Deno.env.set("SUITE_AUTH_MODE", "current");
  try {
    assertEquals(resolveSuiteAuthMode({}), "current");
  } finally {
    if (prev == null) Deno.env.delete("SUITE_AUTH_MODE");
    else Deno.env.set("SUITE_AUTH_MODE", prev);
  }
});
