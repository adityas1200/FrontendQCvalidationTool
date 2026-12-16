/**
 * KPI extraction from playwright-runtime payloads.
 * Source of truth for FE + Python parity fixtures (Y5 / §7 #10).
 */

const KPI_SKIP_KEYS = new Set([
  "filters_applied", "nbrx_elements_found", "extraction_error", "raw_value", "raw_extraction",
  "screenshot", "screenshot_b64", "screenshot_url", "error", "ok", "note",
  "title", "url", "result", "extracted", "report_url", "debug", "page_snapshot",
  "provider", "screenshot_b64", "live_url", "requested_mode", "fallback_reason",
]);

const KPI_META_KEYS = new Set([
  "combo_id", "combination_id", "requested_filters", "filter_verification", "execution_status", "execution", "created_at", "run_id", "result_id",
  "via", "role", "nth", "selector", "locator", "snapshot", "clicked", "opened",
  "option", "clickedText", "job_id", "source", "filter", "filters",
  "metric", "time_bucket", "timebucket", "navigation", "area", "region", "territory",
  "time_grain", "time_grain_retry", "chart_title", "show_data_error", "mstr_error_dismissed",
  "tabledata_rejected", "filters_applied", "dossier_ready",
  "periods", "missing", "unparsed_periods", "consecutive", "trend_error", "grains",
  "show_data_debug", "show_data_error", "extract_via", "first_col0", "selected_grain",
  "time_grain_click", "grain_retries", "headers", "tableData", "tabledata",
  "dates", "dates_iso", "log", "timings", "on_screen_selection",
  // Nested playwright maps — never KPI rows (keep aligned with KPI_VALUE_NOISE).
  "results_by_id", "diagnostics", "kpi_display", "locators",
  // Reference-script diagnostics (Geography / crosstab) — not comparable KPIs.
  "subtab", "metrics_check", "load_after_filters",
]);

const KPI_NOISE_NORM = new Set(
  [...KPI_SKIP_KEYS, ...KPI_META_KEYS].map((k) => k.toLowerCase().replace(/[^a-z0-9]/g, "")),
);

export function isKpiNoiseKey(k: string) {
  const raw = String(k || "");
  if (!raw || raw.startsWith("__")) return true;
  if (KPI_SKIP_KEYS.has(raw) || KPI_META_KEYS.has(raw)) return true;
  if (
    /(?:^|[_\s-])(grid_ready|show_data|show_data_debug|show_data_error|open_result|navigation|filters_applied|popup_debug|debug)$/i.test(raw) ||
    /_(grid_ready|show_data|show_data_debug|show_data_error|open_result|navigation|filters_applied|popup_debug|debug)$/i.test(raw)
  ) return true;
  return KPI_NOISE_NORM.has(raw.toLowerCase().replace(/[^a-z0-9]/g, ""));
}

export function looksLikeLocatorJunk(v: unknown): boolean {
  if (typeof v !== "string") return false;
  const s = v.trim().toLowerCase();
  return s.startsWith("aria-") || s === "via" || s.includes("locator") || s.includes("row-grid");
}

export function looksLikeComboLabel(k: string) {
  return (
    / \/ /.test(k)
    || /^combo[_ ]?\d+/i.test(k)
    || /^filter #\d+/i.test(k)
    // Filter-matrix labels from playwright (e.g. "Area: AA - East Region: Total …").
    || (/:\s/.test(k) && /(area|region|territory|time\s*bucket|filter)/i.test(k))
  );
}

export function unwrapKpiLeaf(v: any): any {
  if (v === null || v === undefined || typeof v === "boolean") return undefined;
  if (looksLikeLocatorJunk(v)) return undefined;
  if (typeof v === "number" || typeof v === "string") return v;
  if (Array.isArray(v)) return v.length ? v : undefined;
  if (typeof v !== "object") return undefined;
  if (v.value !== undefined) {
    const inner = unwrapKpiLeaf(v.value);
    if (inner !== undefined) return inner;
  }
  const keys = Object.keys(v).filter((k) => !isKpiNoiseKey(k));
  if (!keys.length) return undefined;
  if (keys.some((k) => looksLikeComboLabel(k))) return undefined;
  const cleaned: Record<string, any> = {};
  for (const k of keys) {
    const u = unwrapKpiLeaf(v[k]);
    if (u !== undefined) cleaned[k] = u;
  }
  return Object.keys(cleaned).length ? cleaned : undefined;
}

export function extractKpisFromBlock(block: any): Record<string, any> {
  if (!block || typeof block !== "object" || Array.isArray(block)) return {};
  const out: Record<string, any> = {};
  for (const [k, v] of Object.entries(block)) {
    if (k.startsWith("__")) continue;
    if ((k === "extracted" || k === "result" || k === "results") && v && typeof v === "object" && !Array.isArray(v)) {
      Object.assign(out, extractKpisFromBlock(v));
      continue;
    }
    // Combo-id map: merge each block's KPIs; never keep the uuid as a KPI key.
    if (k === "results_by_id" && v && typeof v === "object" && !Array.isArray(v)) {
      for (const block of Object.values(v as Record<string, unknown>)) {
        if (block && typeof block === "object" && !Array.isArray(block)) {
          Object.assign(out, extractKpisFromBlock(block));
        }
      }
      continue;
    }
    if (isKpiNoiseKey(k)) continue;
    if (v && typeof v === "object" && !Array.isArray(v) && (looksLikeComboLabel(k) || Object.keys(extractKpisFromBlock(v)).length)) {
      const nested = extractKpisFromBlock(v);
      if (looksLikeComboLabel(k) && Object.keys(nested).length) {
        Object.assign(out, nested);
        continue;
      }
    }
    const leaf = unwrapKpiLeaf(v);
    if (leaf !== undefined && !looksLikeComboLabel(k)) out[k] = leaf;
  }
  const td = (block as any).tableData || (block as any).tabledata;
  if (td && !out.tableData) out.tableData = td;
  if (Object.keys(out).length) return out;
  const nested = Object.entries(block).filter(([k, v]) => {
    if (isKpiNoiseKey(k) && k !== "extracted" && k !== "result" && k !== "results") return false;
    return !!v && typeof v === "object" && !Array.isArray(v);
  });
  if (nested.length === 1) return extractKpisFromBlock(nested[0][1]);
  return out;
}

export function extractKpisFromRun(rr: any): Record<string, any> | null {
  if (!rr) return null;
  const candidates = [
    rr?.extracted?.result?.kpis,
    rr?.extracted?.result?.extracted,
    rr?.extracted?.result,
    rr?.extracted?.kpis,
    rr?.extracted?.extracted,
    rr?.result?.extracted,
    rr?.result,
    rr?.extracted,
    rr,
  ];
  for (const ex of candidates) {
    if (!ex || typeof ex !== "object" || Array.isArray(ex)) continue;
    if (ex.kpis && typeof ex.kpis === "object" && !Array.isArray(ex.kpis)) {
      const fromKpis = extractKpisFromBlock(ex.kpis);
      if (Object.keys(fromKpis).length) return fromKpis;
    }
    const flat = extractKpisFromBlock(ex);
    if (Object.keys(flat).length) return flat;
    const comboKeys = Object.keys(ex).filter((k) => !k.startsWith("__") && !isKpiNoiseKey(k));
    const comboBlocks = comboKeys.filter((k) => ex[k] && typeof ex[k] === "object" && !Array.isArray(ex[k]));
    if (comboBlocks.length && comboBlocks.length === comboKeys.length) {
      const merged: Record<string, any> = {};
      for (const ck of comboBlocks) Object.assign(merged, extractKpisFromBlock(ex[ck]));
      if (Object.keys(merged).length) return merged;
    }
  }
  return null;
}
