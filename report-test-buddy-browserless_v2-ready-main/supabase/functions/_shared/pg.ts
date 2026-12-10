// Direct Postgres client for DB_BACKEND=rds only.
// TLS always verifies the AWS RDS CA bundle. Never rejectUnauthorized:false.
// For SSM tunnels (host localhost / 127.0.0.1): verify CA, skip hostname check.

import postgres from "npm:postgres@3.4.5";
import { readFileSync, existsSync } from "node:fs";
import tls from "node:tls";

export type Sql = ReturnType<typeof postgres>;

const DEFAULT_CA_CANDIDATES = [
  "/app/certs/global-bundle.pem",
];

/** Resolve path to AWS RDS global-bundle.pem (baked into the backend image). */
export function resolveRdsCaPath(): string {
  const fromEnv = (Deno.env.get("RDS_CA_BUNDLE") || "").trim();
  const candidates = fromEnv ? [fromEnv, ...DEFAULT_CA_CANDIDATES] : DEFAULT_CA_CANDIDATES;
  for (const p of candidates) {
    if (p && existsSync(p)) return p;
  }
  throw new Error(
    `RDS CA bundle not found (set RDS_CA_BUNDLE or bake /app/certs/global-bundle.pem). Tried: ${candidates.join(", ")}`,
  );
}

function isLoopbackHost(host: string): boolean {
  const h = host.trim().toLowerCase();
  return h === "localhost" || h === "127.0.0.1" || h === "::1" || h === "[::1]";
}

function databaseUrlHost(databaseUrl: string): string {
  try {
    return new URL(databaseUrl).hostname || "";
  } catch {
    throw new Error("DATABASE_URL is not a valid URL");
  }
}

function buildSslOptions(databaseUrl: string): tls.ConnectionOptions {
  const caPath = resolveRdsCaPath();
  const ca = readFileSync(caPath, "utf8");
  const host = databaseUrlHost(databaseUrl);
  const loopback = isLoopbackHost(host);

  return {
    ca,
    // Always verify the certificate chain against the RDS CA.
    rejectUnauthorized: true,
    // SSM port-forward presents the RDS cert on 127.0.0.1 — skip name match only then.
    checkServerIdentity: loopback
      ? () => undefined
      : (hostname, cert) => tls.checkServerIdentity(hostname, cert),
  };
}

/** Create a postgres.js client from DATABASE_URL. Caller must close via sql.end(). */
export function createRdsSql(databaseUrl?: string): Sql {
  const url = (databaseUrl ?? Deno.env.get("DATABASE_URL") ?? "").trim();
  if (!url) {
    throw new Error("DATABASE_URL is required when DB_BACKEND=rds");
  }
  return postgres(url, {
    max: 1,
    idle_timeout: 5,
    connect_timeout: 15,
    prepare: false,
    ssl: buildSslOptions(url),
    // Connection string may include sslmode=require; our ssl object owns verification.
    onnotice: () => {},
  });
}
