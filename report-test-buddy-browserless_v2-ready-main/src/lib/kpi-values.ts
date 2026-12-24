import { deriveExecutionOutcome, executionErrors, outcomeStatus } from "../../supabase/functions/_shared/execution-status";
import { compareTables } from "./tableCompare";
import { pickTrendView } from "./trend-payload";

/** Shared unwrap + noise filter for stored test_results actual/expected. */

// Raw key spellings (underscored / camelCase / already-normalized). Entries are
// normalized via normKpiKey before membership checks so "where_clause" and
// "whereclause" both match — mixed forms here previously let warehouse
// `where_clause` leak as a phantom KPI and flip Run Detail headers to fail
// while scenario cards (with assertion_spec) still showed pass.
const KPI_VALUE_NOISE_KEYS = [
  "comboid", "combinationid", "combo_id", "combination_id",
  "requestedfilters", "requested_filters", "executionstatus", "execution_status",
  "filterverification", "filter_verification", "createdat", "created_at",
  "runid", "run_id", "resultid", "result_id",
  "error", "message", "filter", "filters", "filters_applied", "source",
  "where_clause", "whereclause",
  "sql", "row", "metric", "value", "values", "ok", "note", "screenshot",
  "tabledata", "tableData", "showdata", "show_data", "showdatadebug", "show_data_debug",
  "showdataerror", "show_data_error", "showdataopen", "show_data_open",
  "extractvia", "extract_via", "firstcol0", "first_col0", "selectedgrain", "selected_grain",
  "timegrainclick", "time_grain_click", "grainretries", "grain_retries",
  "headers", "periods", "missing", "unparsedperiods", "unparsed_periods",
  "consecutive", "trenderror", "trend_error",
  "logs", "script", "missing_periods", "missingperiods",
  "timegrain", "time_grain", "grains", "navigation", "tabledatarejected", "tabledata_rejected",
  // Keep this aligned with KPI_META_KEYS / isKpiNoiseKey in extractKpisFromRun.ts.
  // When the two drift, the Runs page renders bookkeeping fields (time_bucket,
  // results_by_id, area, region, ...) as phantom KPI rows that sit at "pending"
  // and drag the overall result to pending/fail, while the Latest result tab —
  // which filters them — shows pass.
  "timebucket", "time_bucket", "area", "region", "territory", "charttitle", "chart_title",
  "mstrerrordismissed", "mstr_error_dismissed",
  "dossierready", "dossier_ready", "timegrainretry", "time_grain_retry",
  "via", "role", "nth", "selector", "locator",
  "snapshot", "clicked", "opened", "option", "clickedtext", "clickedText", "jobid", "job_id",
  "provider", "screenshotb64", "screenshot_b64", "liveurl", "live_url",
  "requestedmode", "requested_mode", "fallbackreason", "fallback_reason",
  "resultsbyid", "results_by_id", "diagnostics", "onscreenselection", "on_screen_selection",
  "kpidisplay", "kpi_display",
  // Reference-script timing / metric-picker diagnostics — not grid KPIs. When these
  // land expected-only they kept Geography / crosstab results pending or failed
  // while the matched "Geography Details" table already passed.
  "subtab", "metrics_check", "metricscheck", "load_after_filters", "loadafterfilters",
];

export const KPI_VALUE_NOISE = new Set(
  KPI_VALUE_NOISE_KEYS.map((k) => k.toLowerCase().replace(/[^a-z0-9]/g, "")),
);

export function normKpiKey(k: string) {
  return String(k || "").toLowerCase().replace(/[^a-z0-9]/g, "");
}

/** Filter-matrix / combo labels mistaken for KPI names (e.g. "Total | Total | All | Latest Week"). */
/**
 * Filter-combination label used as a map key — never a KPI name.
 * Keep IDENTICAL to backend looks_like_combo_label
 * (backend_py/src/rtb_backend/browserless/kpis.py); shared parity cases live in
 * src/lib/combo-label-cases.json and are tested on both sides.
 */
export function looksLikeFilterLabelKpi(k: string) {
  const raw = String(k || "").trim();
  if (!raw) return false;
  if (/^combo[_ ]?\d+/i.test(raw) || /^filter #\d+/i.test(raw)) return true;
  // Slash-joined labels with any spacing ("AA - East  / Total", "Total/Total/…/Total"):
  // a slash with whitespace on either side, or 2+ slashes unless the key is date-only.
  if (/\s\/|\/\s/.test(raw)) return true;
  if ((raw.match(/\//g) || []).length >= 2 && !/^[\d\s/.-]+$/.test(raw)) return true;
  // Pipe-joined filter chips, any spacing.
  if ((raw.match(/\|/g) || []).length >= 2) return true;
  // Multi-segment filter paths from trend scripts (": Total : Prostate : …").
  if ((raw.match(/:\s*/g) || []).length >= 3) return true;
  return /:\s/.test(raw) && /(area|region|territory|time\s*bucket|filter)/i.test(raw);
}

export function isKpiValueNoise(k: string) {
  const raw = String(k || "");
  if (!raw || raw.startsWith("__")) return true;
  const normalized = normKpiKey(raw);
  if (KPI_VALUE_NOISE.has(normalized)) return true;
  if (looksLikeFilterLabelKpi(raw)) return true;
  // Playwright extractors often append readiness/debug metadata to the KPI
  // name itself (for example "Row Count - ..._grid_ready"). It is runtime
  // bookkeeping, never a second KPI.
  return normalized.endsWith("gridready");
}

/** Flatten playwright `results_by_id` / combo-keyed maps into a single KPI leaf map. */
function flattenNestedResultMaps(map: Record<string, any>): Record<string, any> {
  const out: Record<string, any> = {};
  for (const block of Object.values(map)) {
    if (!block || typeof block !== "object" || Array.isArray(block)) continue;
    for (const [k, v] of Object.entries(block)) {
      if (isKpiValueNoise(k)) continue;
      // Skip nested objects (diagnostics, locators, …); keep scalars / arrays / tables.
      if (v !== null && typeof v === "object" && !Array.isArray(v) && !isStoredTableValue(v)) continue;
      if (out[k] === undefined) out[k] = v;
    }
  }
  return out;
}

function isPlainObjectNest(v: unknown): boolean {
  return !!v && typeof v === "object" && !Array.isArray(v) && !isStoredTableValue(v);
}

/** Template combo row (requested_filters / filter_verification / …) — mirrors backend is_combo_row. */
const COMBO_ROW_MARKERS = ["requested_filters", "filter_verification", "filters_applied", "combo_id"];
export function isComboRow(v: unknown): boolean {
  return isPlainObjectNest(v) && COMBO_ROW_MARKERS.some((m) => m in (v as Record<string, unknown>));
}

function isNestedComboOrResultMapKey(k: string, v: unknown): boolean {
  if (normKpiKey(k) === "resultsbyid") return true;
  if (looksLikeFilterLabelKpi(k) && isPlainObjectNest(v)) return true;
  if (!isPlainObjectNest(v)) return false;
  // A combo row under any key format (e.g. template default label "0").
  if (isComboRow(v)) return true;
  // Reference extracts with no filter combo often land under the literal key "null".
  if (k === "null" || k === "undefined") return true;
  // Combo labels from filter matrix (e.g. "Area: AA - East Region: Total …").
  if (/:\s/.test(k) && /(area|region|territory|time\s*bucket|filter)/i.test(k)) return true;
  return false;
}

export function unwrapStoredValues(side: any): Record<string, any> {
  if (!side || typeof side !== "object") return {};
  const fromValues = (side.values && typeof side.values === "object" && !Array.isArray(side.values))
    ? side.values
    : null;
  let raw: Record<string, any> = fromValues ? { ...fromValues } : { ...side };

  // Prefer results_by_id (canonical combo map) over sibling combo-label keys.
  if (raw.results_by_id && typeof raw.results_by_id === "object" && !Array.isArray(raw.results_by_id)) {
    raw = flattenNestedResultMaps(raw.results_by_id as Record<string, any>);
  } else {
    const nestedEntries = Object.entries(raw).filter(([k, v]) => isNestedComboOrResultMapKey(k, v));
    const nonNoiseKeys = Object.keys(raw).filter((k) => !isKpiValueNoise(k));
    if (nestedEntries.length && nestedEntries.length === nonNoiseKeys.length) {
      const merged: Record<string, any> = {};
      for (const [, block] of nestedEntries) {
        Object.assign(merged, flattenNestedResultMaps({ _: block as Record<string, any> }));
      }
      raw = merged;
    } else if (nonNoiseKeys.length) {
      // Python extract_kpis_from_block: when every remaining value is a nested
      // object (phantom combo id / "null"), peel one level to KPI leaves.
      const objectNests = Object.entries(raw).filter(
        ([k, v]) => !isKpiValueNoise(k) && isPlainObjectNest(v),
      );
      if (objectNests.length === nonNoiseKeys.length) {
        raw = flattenNestedResultMaps(Object.fromEntries(objectNests));
      }
    }
  }

  // Sync often spreads full KPI evidence at the top level, then overwrites
  // `values` with a partial map. Merge top-level scalars so those KPIs are not lost.
  if (fromValues) {
    for (const [k, v] of Object.entries(side)) {
      if (k === "values" || isKpiValueNoise(k)) continue;
      if (v !== null && typeof v === "object" && !Array.isArray(v) && !isStoredTableValue(v)) continue;
      if (raw[k] === undefined) raw[k] = v;
    }
  }

  const TREND_KEEP = new Set([
    "grains", "periods", "missing", "unparsed_periods", "unparsedperiods",
    "consecutive", "trend_error", "trenderror", "time_grain", "timegrain",
  ]);
  const out: Record<string, any> = {};
  for (const [k, v] of Object.entries(raw)) {
    const keepTrend = TREND_KEEP.has(normKpiKey(k)) || /^trendcheck/i.test(normKpiKey(k));
    // Trend evidence stays on the values map for Latest result panels even though
    // it is noise for KPI *name* lists.
    if (isKpiValueNoise(k) && !keepTrend) continue;
    if (isNestedComboOrResultMapKey(k, v)) continue;
    // Scalars / arrays / tables only — plain diagnostic objects (subtab, timings,
    // metrics_check, …) must not become phantom KPI rows. Grains maps are kept.
    if (isPlainObjectNest(v) && !keepTrend) continue;
    out[k] = v;
  }
  return out;
}

export function lookupStoredKpiValue(map: Record<string, any>, name: string): any {
  if (map[name] !== undefined) return map[name];
  const want = normKpiKey(name);
  const exact = Object.keys(map).find((key) => normKpiKey(key) === want);
  if (exact) return map[exact];
  if (want === "count") {
    const rowCounts = Object.keys(map).filter((key) =>
      /^rowcount/.test(normKpiKey(key))
    );
    if (rowCounts.length === 1) return map[rowCounts[0]];
  }
  return undefined;
}

export function configuredKpiNames(spec: any): string[] {
  if (!spec || typeof spec !== "object") return [];
  if (Array.isArray(spec.kpis)) {
    const configured = spec.kpis
      .map((k: any) => String(k?.label || k?.name || k || "").trim())
      .filter((k: string) => k && !isKpiValueNoise(k));
    if (configured.length) return configured;
  }
  const tols = spec.kpi_tolerances && typeof spec.kpi_tolerances === "object"
    ? Object.keys(spec.kpi_tolerances).filter((k) => k && !isKpiValueNoise(k))
    : [];
  if (tols.length) return tols;
  return [];
}

function cleanKpiTolerances(tols: any): Record<string, any> {
  if (!tols || typeof tols !== "object" || Array.isArray(tols)) return {};
  const out: Record<string, any> = {};
  for (const [k, v] of Object.entries(tols)) {
    if (!k || isKpiValueNoise(k)) continue;
    out[k] = v;
  }
  return out;
}

export function storedKpiTolerances(actual: any, spec: any): Record<string, any> {
  const snapshot = cleanKpiTolerances(actual?.tolerances_snapshot);
  if (Object.keys(snapshot).length) return snapshot;
  return cleanKpiTolerances(spec?.kpi_tolerances);
}

export function storedKpiSpec(actual: any, spec: any): any {
  return {
    ...(spec && typeof spec === "object" ? spec : {}),
    kpi_tolerances: storedKpiTolerances(actual, spec),
  };
}

export type KpiCompareOp = "eq" | "lte" | "gte" | "gt" | "lt";

function toNum(v: any): number {
  if (v === null || v === undefined) return NaN;
  if (typeof v === "number") return v;
  const n = Number(String(v).replace(/[,\s%$]/g, ""));
  return Number.isFinite(n) ? n : NaN;
}

/** Legacy helper for callers that intentionally need one shared condition. */
export function getGlobalCompareOp(tols: Record<string, any> | undefined): KpiCompareOp {
  for (const v of Object.values(tols || {})) {
    const op = v && typeof v === "object" ? v.op : undefined;
    if (op === "lte" || op === "gte" || op === "gt" || op === "lt" || op === "eq") return op;
  }
  return "eq";
}

export function resolveKpiTol(tols: Record<string, any> | undefined, name: string): {
  value: number;
  unit: string;
  op: KpiCompareOp;
} {
  const map = tols && typeof tols === "object" ? tols : {};
  let entry = map[name];
  if (entry == null) {
    const want = normKpiKey(name);
    const hit = Object.keys(map).find((k) => normKpiKey(k) === want);
    entry = hit ? map[hit] : undefined;
  }
  const value = typeof entry === "number" ? entry : Number(entry?.value);
  const op = typeof entry === "object" ? entry?.op : undefined;
  return {
    value: Number.isFinite(value) ? value : 0,
    unit: (typeof entry === "object" && entry?.unit) || "pct",
    op: op === "lte" || op === "gte" || op === "gt" || op === "lt" || op === "eq" ? op : "eq",
  };
}

/** Numeric KPI pass/fail matching ScenarioDetail Latest result (`evalPass`). */
export function evalNumericKpiPass(
  actual: any,
  expected: any,
  tol?: { value?: number; unit?: string; op?: string },
): boolean | null {
  if (actual == null || expected == null) return null;
  const a = toNum(actual);
  const e = toNum(expected);
  if (!(Number.isFinite(a) && Number.isFinite(e))) return null;
  const t = Number.isFinite(Number(tol?.value)) ? Math.abs(Number(tol.value)) : 0;
  const op = tol?.op || "eq";
  const allowance = tol?.unit === "abs" ? t : (e === 0 ? t : Math.abs(e) * t / 100);
  if (op === "lte") return a <= e + allowance;
  if (op === "gte") return a >= e - allowance;
  if (op === "gt") return a > e + allowance;
  if (op === "lt") return a < e - allowance;
  return Math.abs(a - e) <= allowance;
}

const DATE_VALUE_RE = new RegExp(
  [
    String.raw`\d{1,2}\s*[\/.\-]\s*\d{1,2}\s*[\/.\-]\s*\d{2,4}`,
    String.raw`[A-Za-z]{3,9}\.?\s+\d{1,2}\s*[-,]?\s*\d{2,4}`,
    String.raw`\d{1,2}\s+[A-Za-z]{3,9}\.?\s*[-,]?\s*\d{2,4}`,
    String.raw`\d{4}-\d{2}-\d{2}`,
  ].join("|"),
  "i",
);

export const looksLikeStoredDateValue = (v: any): boolean =>
  typeof v === "string" && !!v.trim() && DATE_VALUE_RE.test(v.trim());

export const normalizeStoredDateText = (v: any) =>
  String(v ?? "").replace(/\s+/g, " ").replace(/\s*[-,]\s*/g, " ").trim().toLowerCase();

const MONTH_INDEX: Record<string, number> = {
  jan: 0, january: 0,
  feb: 1, february: 1,
  mar: 2, march: 2,
  apr: 3, april: 3,
  may: 4,
  jun: 5, june: 5,
  jul: 6, july: 6,
  aug: 7, august: 7,
  sep: 8, sept: 8, september: 8,
  oct: 9, october: 9,
  nov: 10, november: 10,
  dec: 11, december: 11,
};

function utcDateValue(year: number, month: number, day: number): number | null {
  if (!Number.isFinite(year) || !Number.isFinite(month) || !Number.isFinite(day)) return null;
  const ts = Date.UTC(year, month, day);
  const d = new Date(ts);
  return d.getUTCFullYear() === year && d.getUTCMonth() === month && d.getUTCDate() === day ? ts : null;
}

export function parseStoredDateValue(v: any): number | null {
  if (!looksLikeStoredDateValue(v)) return null;
  const raw = String(v ?? "").trim();
  const yearFirst = raw.match(/^(\d{4})\s*-\s*(\d{1,2})\s*-\s*(\d{1,2})$/);
  if (yearFirst) return utcDateValue(Number(yearFirst[1]), Number(yearFirst[2]) - 1, Number(yearFirst[3]));

  const numeric = raw.match(/^(\d{1,2})\s*[\/.\-]\s*(\d{1,2})\s*[\/.\-]\s*(\d{2,4})$/);
  if (numeric) {
    const [, m, d, y] = numeric;
    return utcDateValue(Number(y.length === 2 ? `20${y}` : y), Number(m) - 1, Number(d));
  }

  const monthFirst = raw.match(/^([A-Za-z]{3,9})\.?\s+(\d{1,2})\s*[-,]?\s*(\d{2,4})$/);
  if (monthFirst) {
    const month = MONTH_INDEX[monthFirst[1].toLowerCase()];
    return utcDateValue(Number(monthFirst[3].length === 2 ? `20${monthFirst[3]}` : monthFirst[3]), month, Number(monthFirst[2]));
  }

  const dayFirst = raw.match(/^(\d{1,2})\s+([A-Za-z]{3,9})\.?\s*[-,]?\s*(\d{2,4})$/);
  if (dayFirst) {
    const month = MONTH_INDEX[dayFirst[2].toLowerCase()];
    return utcDateValue(Number(dayFirst[3].length === 2 ? `20${dayFirst[3]}` : dayFirst[3]), month, Number(dayFirst[1]));
  }
  return null;
}

export function evalStoredDatePass(
  actual: any,
  expected: any,
  tol?: { value?: number; unit?: string; op?: string },
): boolean | null {
  const a = parseStoredDateValue(actual);
  const e = parseStoredDateValue(expected);
  if (a == null || e == null) {
    return normalizeStoredDateText(actual) === normalizeStoredDateText(expected);
  }
  const op = tol?.op || "eq";
  const dayMs = 24 * 60 * 60 * 1000;
  const allowance = Number.isFinite(Number(tol?.value))
    ? Math.abs(Number(tol?.value)) * (tol?.unit === "abs" ? dayMs : 0)
    : 0;
  if (op === "lte") return a <= e + allowance;
  if (op === "gte") return a >= e - allowance;
  if (op === "gt") return a > e + allowance;
  if (op === "lt") return a < e - allowance;
  return Math.abs(a - e) <= allowance;
}

function recordsToTable(records: any[]): { columns: string[]; rows: any[][] } | null {
  if (!records?.length || typeof records[0] !== "object" || Array.isArray(records[0])) return null;
  const columns: string[] = [];
  for (const rec of records) {
    for (const k of Object.keys(rec || {})) {
      const n = normKpiKey(k);
      if (n === "via" || k.startsWith("__") || /^col\d+$/i.test(k)) continue;
      if (!columns.includes(k)) columns.push(k);
    }
  }
  if (!columns.length) return null;
  return { columns, rows: records.map((rec) => columns.map((c) => rec?.[c] ?? "")) };
}

function columnLabel(c: any, i: number) {
  if (c == null) return `Col ${i + 1}`;
  if (typeof c === "string" || typeof c === "number") return String(c);
  return String(c.name || c.label || c.title || c.key || `Col ${i + 1}`);
}

export function toStoredTableModel(v: any): { columns: string[]; rows: any[][] } | null {
  if (v == null || typeof v === "boolean" || typeof v === "number" || typeof v === "string") return null;
  if (Array.isArray(v)) {
    if (!v.length) return null;
    if (typeof v[0] === "object" && v[0] && !Array.isArray(v[0])) return recordsToTable(v);
    if (Array.isArray(v[0])) {
      const first = v[0].map((c: any, i: number) => columnLabel(c, i));
      return { columns: first, rows: v.slice(1) };
    }
    return { columns: ["Value"], rows: v.map((cell) => [cell]) };
  }
  if (typeof v !== "object") return null;
  const nested = [v.data, v.grid, v.graph, v.table, v.tableData, v.tabledata, v.dataset]
    .find((x) => x && (Array.isArray(x) || typeof x === "object"));
  if (nested && nested !== v) {
    const inner = toStoredTableModel(nested);
    if (inner) return inner;
  }
  if (Array.isArray(v.rows)) {
    if (v.rows[0] && typeof v.rows[0] === "object" && !Array.isArray(v.rows[0])) return recordsToTable(v.rows);
    if (Array.isArray(v.rows[0])) {
      const rawCols = Array.isArray(v.headers)
        ? (v.headers as any[]).map(columnLabel)
        : Array.isArray(v.columns) ? (v.columns as any[]).map(columnLabel) : null;
      const keep = (rawCols || []).map((h, i) => {
        if (i === 0 && /^col_?\d+$/i.test(h) && (v.rows || []).some((r: any) => r?.[0] && !/^[\d,.%()\s-]+$/.test(String(r[0])))) return "Metric";
        return /^col_?\d+$/i.test(h) ? null : h;
      });
      const cols = keep.filter((h): h is string => !!h);
      const idx = keep.map((h, i) => (h ? i : -1)).filter((i) => i >= 0);
      if (cols.length) return { columns: cols, rows: (v.rows as any[][]).map((row) => idx.map((i) => row?.[i])) };
      return toStoredTableModel(v.rows);
    }
  }
  return null;
}

export function isStoredTableValue(v: any): boolean {
  return !!toStoredTableModel(v);
}

export type StoredResultStatus = "pass" | "fail" | "pending";

export type StoredResultKpiRow = {
  k: string;
  a: any;
  e: any;
  diff: number | null;
  deltaPct: number | null;
  pass: boolean | null;
  error?: string | null;
  skipped?: boolean;
};

export function evalStoredKpiValue(
  actual: any,
  expected: any,
  tol?: { value?: number; unit?: string; op?: string },
): boolean | null {
  if (actual == null || expected == null) return null;
  const actualTable = toStoredTableModel(actual);
  const expectedTable = toStoredTableModel(expected);
  if (actualTable || expectedTable) {
    if (!actualTable || !expectedTable) return null;
    return compareTables(
      actualTable,
      expectedTable,
      { value: Number(tol?.value) || 0, unit: (tol?.unit === "abs" ? "abs" : "pct"), op: (tol?.op as any) || "eq" },
      { skipChangeRows: true },
    ).pass;
  }
  if (looksLikeStoredDateValue(actual) || looksLikeStoredDateValue(expected)) {
    return evalStoredDatePass(actual, expected, tol);
  }
  const numeric = evalNumericKpiPass(actual, expected, tol);
  if (numeric !== null) return numeric;
  const a = toNum(actual);
  const e = toNum(expected);
  if (Number.isFinite(a) || Number.isFinite(e)) return null;
  return String(actual) === String(expected);
}

function isCountAliasKey(k: string) {
  const n = normKpiKey(k);
  return n === "count" || n === "recordcount" || /^rowcount/.test(n);
}

export function storedResultKpiNames(actual: any, expected: any, spec: any): string[] {
  const actualMap = unwrapStoredValues(actual);
  const expectedMap = unwrapStoredValues(expected);
  // Use the live case configuration to decide which KPI rows are visible.
  // The run snapshot still supplies historical tolerance values, but it must
  // not resurrect KPIs that have since been removed from the case.
  const currentToleranceKpis =
    spec?.kpi_tolerances && typeof spec.kpi_tolerances === "object"
      ? Object.keys(spec.kpi_tolerances).filter((k) => k && !isKpiValueNoise(k))
      : [];
  const configured = currentToleranceKpis.length
    ? currentToleranceKpis
    : configuredKpiNames(spec);
  const available = [...Object.keys(actualMap), ...Object.keys(expectedMap)].filter((k) => !isKpiValueNoise(k));
  if (configured.length) return configured;
  // Reference scripts often emit the same number under several labels
  // (Count / Record Count / record_count / "Row Count" / subtab title).
  // Without a configured list, keep one count row — not every alias.
  const fallback = Array.from(new Set(available)).filter((k) => !isKpiValueNoise(k));
  const countAliases = fallback.filter(isCountAliasKey);
  if (countAliases.length <= 1) return fallback;
  const preferred =
    countAliases.find((k) => /^rowcount$/i.test(normKpiKey(k))) ||
    countAliases.find((k) => normKpiKey(k) === "count") ||
    countAliases[0];
  return [preferred, ...fallback.filter((k) => !isCountAliasKey(k))];
}

export function overallFromStoredKpiRows(rows: Array<{ pass: boolean | null | undefined }>): StoredResultStatus {
  if (!rows.length) return "pending";
  if (rows.some((row) => row.pass === false)) return "fail";
  if (rows.some((row) => row.pass !== true)) return "pending";
  return "pass";
}

function toStoredStatus(status: any): StoredResultStatus {
  return status === "pass" || status === "fail" || status === "pending" ? status : "pending";
}

export function deriveStoredResultRows({
  actual,
  expected,
  spec,
  scenarioType,
  diff: storedDiff,
  fallbackStatus,
}: {
  actual: any;
  expected: any;
  spec?: any;
  scenarioType?: string;
  diff?: any;
  fallbackStatus?: string | null;
}): {
  rows: StoredResultKpiRow[];
  status: StoredResultStatus;
  derived: boolean;
} {
  // A payload error always fails the result, but the values that were
  // extracted are still shown alongside the error.
  const payloadError = !!(firstPayloadError(actual) || firstPayloadError(expected) || executionErrors(actual).length || executionErrors(expected).length);
  // Stale DB/comparison `pending` is not execution evidence. Latest result and
  // Sync already clear it so a completed KPI compare can show pass/fail; Runs /
  // StoredResultTable must do the same or they stay pending forever after Sync
  // wrote status=pending (e.g. while a phantom results_by_id row was unresolved).
  const contractStatus = (comparison: StoredResultStatus) =>
    outcomeStatus(deriveExecutionOutcome({
      status: fallbackStatus === "pending" ? undefined : fallbackStatus,
      actual,
      expected,
    }, comparison));
  if (payloadError) fallbackStatus = "fail";
  if (payloadError && String(scenarioType || "").toLowerCase() === "trend") {
    return { rows: [], status: "fail", derived: true };
  }
  if (String(scenarioType || "").toLowerCase() === "trend") {
    const trend = pickTrendView(
      actual,
      actual?.values,
      actual?.extracted,
      actual?.extracted?.result,
      expected,
      storedDiff,
    );
    if (!trend?.grains.length) {
      return { rows: [], status: contractStatus(toStoredStatus(fallbackStatus)), derived: false };
    }
    const statuses = trend.grains.map((grain) => {
      const failed =
        grain.consecutive === false ||
        grain.score === 0 ||
        grain.missing.length > 0 ||
        !!grain.trend_error;
      const passed = grain.consecutive === true || grain.score === 1;
      return failed ? "fail" : passed ? "pass" : "pending";
    });
    const status: StoredResultStatus =
      statuses.some((value) => value === "fail") || !!trend.trend_error
        ? "fail"
        : statuses.every((value) => value === "pass")
        ? "pass"
        : "pending";
    return { rows: [], status: contractStatus(status), derived: true };
  }
  const actualMap = unwrapStoredValues(actual);
  const expectedMap = unwrapStoredValues(expected);
  const effectiveSpec = storedKpiSpec(actual, spec);
  const tols = effectiveSpec.kpi_tolerances || {};
  const names = storedResultKpiNames(actual, expected, spec);
  let rows = names.map((k) => {
    let a = lookupStoredKpiValue(actualMap, k);
    let e = lookupStoredKpiValue(expectedMap, k);
    if (names.length === 1 && a == null && isStoredTableValue(actual?.values?.tableData || actual?.tableData)) {
      a = actual?.values?.tableData || actual?.tableData;
    }
    if (names.length === 1 && e == null && isStoredTableValue(expected?.values?.tableData || expected?.tableData)) {
      e = expected?.values?.tableData || expected?.tableData;
    }
    const aN = toNum(a);
    const eN = toNum(e);
    const both = Number.isFinite(aN) && Number.isFinite(eN);
    const diff = both ? aN - eN : null;
    const deltaPct = both && eN !== 0 ? ((diff ?? 0) / Math.abs(eN)) * 100 : null;
    const tol = resolveKpiTol(tols, k);
    const diffEntry = storedDiff && typeof storedDiff === "object"
      ? lookupStoredKpiValue(storedDiff, k)
      : null;
    const error = diffEntry && typeof diffEntry === "object" && typeof diffEntry.error === "string"
      ? diffEntry.error
      : null;
    // The orchestrator records explicit KPI failures such as `no_value` in
    // the diff map. Missing actual/expected values alone compare as pending,
    // so preserve that execution-time failure instead of contradicting the
    // persisted row status in Run Detail.
    const pass = error
      ? false
      : diffEntry?.skipped === true
      ? true
      : evalStoredKpiValue(a, e, tol);
    return { k, a, e, diff, deltaPct, pass, error, skipped: diffEntry?.skipped === true };
  });
  if (!rows.length) return { rows, status: contractStatus(payloadError ? "fail" : toStoredStatus(fallbackStatus)), derived: payloadError };
  const persistedStatus = toStoredStatus(fallbackStatus);
  const hadUnresolvedRows = rows.some((row) => row.pass == null);
  // Main-only (or reference-only) extracts have no opposite-side values yet.
  // That is incomplete comparison → pending — not fail. History/Python used to
  // call empty expected "pass" while Runs coerced missing expected to fail.
  const expectedSideMissing =
    !Object.keys(expectedMap).length || rows.every((row) => row.e == null);
  const actualSideMissing =
    !Object.keys(actualMap).length || rows.every((row) => row.a == null);
  // Once a result has completed, no configured KPI may remain pending — except
  // when an entire side was never extracted (awaiting reference / main script).
  if (persistedStatus !== "pending" && !expectedSideMissing && !actualSideMissing) {
    rows = rows.map((row) => {
      if (row.pass != null) return row;
      return {
        ...row,
        pass: false,
        error:
          row.a == null
            ? "no_value"
            : row.e == null
              ? "no_expected_value"
              : row.error,
      };
    });
  }
  const calculatedStatus = overallFromStoredKpiRows(rows);
  return {
    rows,
    status: contractStatus(payloadError ? "fail" : calculatedStatus),
    derived: payloadError || !(persistedStatus === "fail" && hadUnresolvedRows),
  };
}

export function deriveStoredResultStatus(args: Parameters<typeof deriveStoredResultRows>[0]): StoredResultStatus {
  return deriveStoredResultRows(args).status;
}

function firstPayloadError(side: any): string {
  if (!side || typeof side !== "object") return "";
  const e = side.error;
  // Filter verification is diagnostic only and must not fail the result.
  if (typeof e === "string" && e.trim() && !/^filter verification failed$/i.test(e) && !/^reference filter verification failed$/i.test(e)) {
    return e.trim();
  }
  const message = side.message;
  if (typeof message === "string" && message.trim() && !Object.keys(unwrapStoredValues(side)).length) {
    return message.trim();
  }
  return "";
}

/** RCA text if saved; otherwise the stored run error (same fallback as Latest result history). */
export function storedRunLog(row: { analysis?: string | null; actual?: any; expected?: any } | null | undefined): string {
  const rca = String(row?.analysis || "").trim();
  if (rca) return rca;
  return firstPayloadError(row?.actual) || firstPayloadError(row?.expected) || "";
}

export function storedRunLogIsRca(row: { analysis?: string | null } | null | undefined): boolean {
  return Boolean(String(row?.analysis || "").trim());
}
