// DB backend gate. Postgres is used ONLY when DB_BACKEND=rds.
// When unset/empty, callers must keep using Supabase (existing behaviour).

import { createRdsSql, type Sql } from "./pg.ts";
import { isRdsBackend } from "./db-backend.ts";

export { dbBackend, isRdsBackend, timingSafeEqualString } from "./db-backend.ts";

export async function withRdsSql<T>(fn: (sql: Sql) => Promise<T>): Promise<T> {
  if (!isRdsBackend()) {
    throw new Error("withRdsSql called but DB_BACKEND is not rds");
  }
  const sql = createRdsSql();
  try {
    return await fn(sql);
  } finally {
    await sql.end({ timeout: 5 });
  }
}

export type DbSmokeResult = {
  db_backend: string;
  server_version: string;
  table_counts: Record<string, number>;
};

/** Bounded smoke probe: version + COUNT(*) per public base table (no row data). */
export async function rdsSmokeProbe(): Promise<DbSmokeResult> {
  return await withRdsSql(async (sql) => {
    const verRows = await sql<{ server_version: string }[]>`select version() as server_version`;
    const server_version = verRows[0]?.server_version ?? "";

    const tables = await sql<{ table_name: string }[]>`
      select table_name
      from information_schema.tables
      where table_schema = 'public'
        and table_type = 'BASE TABLE'
      order by table_name
      limit 200
    `;

    const table_counts: Record<string, number> = {};
    for (const { table_name } of tables) {
      table_counts[table_name] = await sqlCountPublicTable(sql, table_name);
    }

    return {
      db_backend: "rds",
      server_version,
      table_counts,
    };
  });
}

async function sqlCountPublicTable(sql: Sql, tableName: string): Promise<number> {
  // Only allow simple public table names (defense in depth).
  if (!/^[a-z][a-z0-9_]*$/i.test(tableName)) {
    throw new Error(`Refusing to count unexpected table name: ${tableName}`);
  }
  const rows = await sql.unsafe(
    `select count(*)::bigint as n from public.${tableName}`,
  ) as { n: string | number | bigint }[];
  const n = rows[0]?.n ?? 0;
  return typeof n === "bigint" ? Number(n) : Number(n);
}
