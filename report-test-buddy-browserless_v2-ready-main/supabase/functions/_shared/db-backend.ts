// Pure DB backend helpers (no Postgres driver import).

export function dbBackend(): string {
  return (Deno.env.get("DB_BACKEND") || "").trim().toLowerCase();
}

export function isRdsBackend(): boolean {
  return dbBackend() === "rds";
}

/** Constant-time string compare (length-aware XOR). */
export function timingSafeEqualString(a: string, b: string): boolean {
  const enc = new TextEncoder();
  const ba = enc.encode(a);
  const bb = enc.encode(b);
  const len = Math.max(ba.length, bb.length);
  let diff = ba.length ^ bb.length;
  for (let i = 0; i < len; i++) {
    diff |= (ba[i] ?? 0) ^ (bb[i] ?? 0);
  }
  return diff === 0;
}
