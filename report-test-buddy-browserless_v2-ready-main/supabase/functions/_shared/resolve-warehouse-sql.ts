/**
 * Exact resolve logic extracted from run-warehouse-sql/index.ts (L52–137)
 * so fixture generation and the Deno function share one implementation.
 */
import { extractFirstTableAlias, qualifyColumn, applyFilterPredicate } from "./sql-filter.ts";

export type ResolveWarehouseSqlInput = {
  filters?: Record<string, unknown> | null;
  filter_pairs?: Array<{ be?: string; value?: unknown } | null> | null;
  where_clause?: string | null;
};

export type ResolveWarehouseSqlResult = {
  resolved_sql: string;
  filter_table_alias: string | null;
};

/** Port of run-warehouse-sql substitution + filter_pairs + where_clause inject. */
export function resolveWarehouseSql(
  sqlText: string,
  opts: ResolveWarehouseSqlInput = {},
): ResolveWarehouseSqlResult {
  const { filters, filter_pairs, where_clause } = opts;

  // Parameter substitution: replace :name with filters[name]
  let resolvedSql = sqlText;
  if (filters && typeof filters === "object") {
    for (const [k, v] of Object.entries(filters)) {
      resolvedSql = resolvedSql.replaceAll(`:${k}`, JSON.stringify(v));
    }
  }

  // Prefer first FROM table alias so join-shared columns are not ambiguous.
  const firstAlias = extractFirstTableAlias(resolvedSql);

  const pairs: { be: string; value: string }[] = Array.isArray(filter_pairs) ? filter_pairs as { be: string; value: string }[] : [];
  const toAppend: string[] = [];
  for (const p of pairs) {
    if (!p?.be) continue;
    const applied = applyFilterPredicate(resolvedSql, p.be, String(p.value ?? ""), firstAlias);
    resolvedSql = applied.sql;
    if (applied.append) toAppend.push(applied.append);
  }

  const legacyWc = (!pairs.length && where_clause && typeof where_clause === "string" && where_clause.trim())
    ? where_clause.trim()
    : "";
  if (toAppend.length || legacyWc) {
    let extra = [toAppend.join(" AND "), legacyWc].filter(Boolean).join(" AND ");
    // Qualify bare "COL" = '…' predicates in legacy where_clause too.
    if (firstAlias && legacyWc) {
      extra = extra.replace(
        /(?<![.\w"])("?)([A-Za-z_][\w$]*)\1(\s*(?:=|<>|!=)\s*'[^']*')/g,
        (_m, _q, col, rest) => `${qualifyColumn(col, firstAlias)}${rest}`,
      );
    }
    let body = resolvedSql.trim().replace(/;\s*$/, "");
    // Find the first top-level (paren depth 0) tail keyword so we don't
    // inject filters into a subquery's WHERE clause.
    const tailKeywords = ["group by", "order by", "having", "qualify", "limit"];
    const lower = body.toLowerCase();
    let depth = 0;
    let splitIdx = -1;
    for (let i = 0; i < body.length; i++) {
      const ch = body[i];
      if (ch === "(") depth++;
      else if (ch === ")") depth = Math.max(0, depth - 1);
      else if (depth === 0) {
        // Only test at word boundaries
        const prev = i === 0 ? " " : body[i - 1];
        if (/\W/.test(prev)) {
          for (const kw of tailKeywords) {
            if (lower.startsWith(kw, i)) {
              const after = body[i + kw.length];
              if (after === undefined || /\W/.test(after)) {
                splitIdx = i;
                break;
              }
            }
          }
          if (splitIdx >= 0) break;
        }
      }
    }
    const head = splitIdx >= 0 ? body.slice(0, splitIdx) : body;
    const tail = splitIdx >= 0 ? body.slice(splitIdx) : "";
    // Detect a top-level WHERE in head (ignore WHEREs inside parens)
    let hasWhere = false;
    {
      let d = 0;
      const lh = head.toLowerCase();
      for (let i = 0; i < head.length; i++) {
        const ch = head[i];
        if (ch === "(") d++;
        else if (ch === ")") d = Math.max(0, d - 1);
        else if (d === 0 && lh.startsWith("where", i)) {
          const prev = i === 0 ? " " : head[i - 1];
          const after = head[i + 5];
          if (/\W/.test(prev) && (after === undefined || /\W/.test(after))) {
            hasWhere = true;
            break;
          }
        }
      }
    }
    const newHead = hasWhere
      ? head.replace(/\s*$/, "") + ` AND (${extra}) `
      : head.replace(/\s*$/, "") + ` WHERE ${extra} `;
    resolvedSql = newHead + tail;
  }

  return { resolved_sql: resolvedSql, filter_table_alias: firstAlias };
}
