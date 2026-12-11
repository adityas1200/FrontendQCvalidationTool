/**
 * Golden fixtures for Python sql_resolve parity.
 * Imports the REAL Deno shared modules — no re-implementation of resolve logic.
 *
 *   supabase/functions/_shared/sql-filter.ts
 *   supabase/functions/_shared/resolve-warehouse-sql.ts  (extracted from run-warehouse-sql L52–137)
 */
import { writeFileSync } from "node:fs";
import { resolve, dirname } from "node:path";
import { fileURLToPath } from "node:url";
import { resolveWarehouseSql } from "../supabase/functions/_shared/resolve-warehouse-sql.ts";
// Re-export path check: sql-filter is what resolveWarehouseSql uses internally.
import "../supabase/functions/_shared/sql-filter.ts";

const __dirname = dirname(fileURLToPath(import.meta.url));

const cases = [
  // --- original 9 ---
  {
    name: "colon_sub",
    sql: "SELECT * FROM t WHERE brand = :brand",
    filters: { brand: "Bayer" },
    filter_pairs: [],
    where_clause: "",
  },
  {
    name: "simple_append",
    sql: "SELECT a FROM sales s",
    filters: null,
    filter_pairs: [{ be: "REGION", value: "West" }],
    where_clause: "",
  },
  {
    name: "join_qualify",
    sql: "SELECT REGION FROM sales s JOIN dim d ON s.id=d.id",
    filters: null,
    filter_pairs: [{ be: "REGION", value: "East" }],
    where_clause: "",
  },
  {
    name: "existing_eq",
    sql: "SELECT * FROM t WHERE REGION = 'Old'",
    filters: null,
    filter_pairs: [{ be: "REGION", value: "New" }],
    where_clause: "",
  },
  {
    name: "where_plus_order",
    sql: "SELECT * FROM t ORDER BY 1",
    filters: null,
    filter_pairs: [{ be: "X", value: "1" }],
    where_clause: "",
  },
  {
    name: "legacy_where",
    sql: "SELECT * FROM sales s",
    filters: null,
    filter_pairs: [],
    where_clause: "REGION = 'West'",
  },
  {
    name: "and_existing_where",
    sql: "SELECT * FROM t WHERE a = 1",
    filters: null,
    filter_pairs: [{ be: "b", value: "2" }],
    where_clause: "",
  },
  {
    name: "quote_escape",
    sql: "SELECT * FROM t",
    filters: null,
    filter_pairs: [{ be: "nm", value: "O'Brien" }],
    where_clause: "",
  },
  {
    name: "subquery_where_inject",
    sql: "SELECT * FROM (SELECT 1 AS REGION FROM dual) s WHERE 1=1 ORDER BY 1",
    filters: null,
    filter_pairs: [{ be: "REGION", value: "Z" }],
    where_clause: "",
  },
  // --- extended (≥25) ---
  {
    name: "colon_in_list",
    sql: "SELECT * FROM t WHERE brand IN (:brands)",
    filters: { brands: ["Bayer", "Monsanto"] },
    filter_pairs: [],
    where_clause: "",
  },
  {
    name: "colon_multi_select_string",
    sql: "SELECT * FROM t WHERE region IN (:regions)",
    filters: { regions: "East,West" },
    filter_pairs: [],
    where_clause: "",
  },
  {
    name: "colon_date_string",
    sql: "SELECT * FROM t WHERE d = :as_of",
    filters: { as_of: "2024-01-15" },
    filter_pairs: [],
    where_clause: "",
  },
  {
    name: "colon_null",
    sql: "SELECT * FROM t WHERE x = :x",
    filters: { x: null },
    filter_pairs: [],
    where_clause: "",
  },
  {
    name: "colon_empty_string",
    sql: "SELECT * FROM t WHERE x = :x",
    filters: { x: "" },
    filter_pairs: [],
    where_clause: "",
  },
  {
    name: "colon_number",
    sql: "SELECT * FROM t WHERE n = :n",
    filters: { n: 42 },
    filter_pairs: [],
    where_clause: "",
  },
  {
    name: "colon_number_vs_string",
    sql: "SELECT * FROM t WHERE n = :n AND s = :s",
    filters: { n: 42, s: "42" },
    filter_pairs: [],
    where_clause: "",
  },
  {
    name: "pair_empty_value",
    sql: "SELECT * FROM t",
    filters: null,
    filter_pairs: [{ be: "REGION", value: "" }],
    where_clause: "",
  },
  {
    name: "pair_double_quotes_in_value",
    sql: "SELECT * FROM t",
    filters: null,
    filter_pairs: [{ be: "nm", value: 'say "hi"' }],
    where_clause: "",
  },
  {
    name: "pair_apostrophe_and_quotes",
    sql: "SELECT * FROM t",
    filters: null,
    filter_pairs: [{ be: "nm", value: "O'Brien \"Jr\"" }],
    where_clause: "",
  },
  {
    name: "pair_unicode",
    sql: "SELECT * FROM t",
    filters: null,
    filter_pairs: [{ be: "nm", value: "München 東京" }],
    where_clause: "",
  },
  {
    name: "alias_from_as",
    sql: "SELECT * FROM sales AS s",
    filters: null,
    filter_pairs: [{ be: "REGION", value: "West" }],
    where_clause: "",
  },
  {
    name: "bare_table_no_alias",
    sql: "SELECT * FROM sales",
    filters: null,
    filter_pairs: [{ be: "REGION", value: "West" }],
    where_clause: "",
  },
  {
    name: "no_where_then_group_by",
    sql: "SELECT REGION, count(*) FROM sales s GROUP BY REGION",
    filters: null,
    filter_pairs: [{ be: "CHANNEL", value: "Retail" }],
    where_clause: "",
  },
  {
    name: "existing_where_then_order_by",
    sql: "SELECT * FROM sales s WHERE 1=1 ORDER BY REGION",
    filters: null,
    filter_pairs: [{ be: "REGION", value: "West" }],
    where_clause: "",
  },
  {
    name: "colon_name_used_twice",
    sql: "SELECT * FROM t WHERE a = :brand OR b = :brand",
    filters: { brand: "Bayer" },
    filter_pairs: [],
    where_clause: "",
  },
  {
    name: "legacy_where_with_alias_qualify",
    sql: "SELECT * FROM sales s JOIN dim d ON s.id=d.id",
    filters: null,
    filter_pairs: [],
    where_clause: "REGION = 'West'",
  },
  {
    name: "legacy_where_ignored_when_pairs",
    sql: "SELECT * FROM t",
    filters: null,
    filter_pairs: [{ be: "A", value: "1" }],
    where_clause: "SHOULD_NOT_APPLY = 'x'",
  },
  {
    name: "multi_pairs_append",
    sql: "SELECT * FROM t",
    filters: null,
    filter_pairs: [
      { be: "REGION", value: "West" },
      { be: "CHANNEL", value: "Retail" },
    ],
    where_clause: "",
  },
  {
    name: "colon_bool",
    sql: "SELECT * FROM t WHERE flag = :flag",
    filters: { flag: true },
    filter_pairs: [],
    where_clause: "",
  },
  {
    name: "where_plus_having_tail",
    sql: "SELECT REGION, count(*) c FROM sales s GROUP BY REGION HAVING count(*) > 0",
    filters: null,
    filter_pairs: [{ be: "CHANNEL", value: "Online" }],
    where_clause: "",
  },
];

if (cases.length < 25) {
  throw new Error(`need ≥25 cases, got ${cases.length}`);
}

const out = cases.map((c) => {
  const r = resolveWarehouseSql(c.sql, {
    filters: c.filters,
    filter_pairs: c.filter_pairs,
    where_clause: c.where_clause,
  });
  return {
    name: c.name,
    sql: c.sql,
    filters: c.filters,
    filter_pairs: c.filter_pairs,
    where_clause: c.where_clause,
    expected_resolved_sql: r.resolved_sql,
    expected_alias: r.filter_table_alias,
  };
});

const dest = resolve(
  __dirname,
  "../backend_py/tests/fixtures/sql_resolve_parity.json",
);
writeFileSync(dest, JSON.stringify(out, null, 2) + "\n", "utf8");
console.log(`wrote ${out.length} fixtures -> ${dest}`);
console.log(
  "source: supabase/functions/_shared/{sql-filter.ts,resolve-warehouse-sql.ts}",
);
