/**
 * CLI: assemble one MSTR template via REAL Deno shared modules (G1).
 * Used by Python runtime (#9b) so output stays byte-identical to fixtures.
 *
 *   node --experimental-strip-types scripts/mstr-assemble-cli.mjs < stdin.json
 * stdin: { kind?, scenario, existing_script?, target, report_url }
 * stdout: { ok, kind, generated_by, code, error? }
 */
import { pathToFileURL } from "node:url";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { readFileSync } from "node:fs";

const __dirname = dirname(fileURLToPath(import.meta.url));
const shared = resolve(__dirname, "../supabase/functions/_shared");

// Polyfill Deno.readTextFile for chart reference loader under Node.
if (typeof globalThis.Deno === "undefined") {
  globalThis.Deno = {
    readTextFile: async (url) => {
      const p = typeof url === "string" ? url : fileURLToPath(url);
      return readFileSync(p, "utf8");
    },
  };
}

const {
  normalizeReportUrl,
  isKpiScenario,
  parseKpiLabels,
  parseKpiNavSteps,
  assembleKpiScript,
} = await import(pathToFileURL(resolve(shared, "mstr-overview-template.ts")).href);
const {
  isRecordCountScenario,
  parseSubTabs,
  parseGridNavSteps,
  isGridScenario,
  parseGridTitle,
  parseGridTimeGrain,
  parseGridColumns,
  assembleGridScript,
} = await import(pathToFileURL(resolve(shared, "mstr-grid-template.ts")).href);
const {
  sanitizeRecordCountNavSteps,
  assembleRecordCountScript,
} = await import(pathToFileURL(resolve(shared, "mstr-record-count-template.ts")).href);
const {
  isChartScenario,
  parseChartTitle,
  parseChartTimeGrain,
  parseChartNavSteps,
  assembleChartScript,
  validateAssembledScript,
} = await import(pathToFileURL(resolve(shared, "mstr-chart-template.ts")).href);
const {
  isTrendCheckScenario,
  parseTrendChartTitle,
  parseTrendTimeGrain,
  parseTrendNavSteps,
  assembleTrendCheckScript,
  TREND_CHECK_KPI,
} = await import(pathToFileURL(resolve(shared, "mstr-trend-check-template.ts")).href);
const {
  isDateScenario,
  parseDateLabels,
  parseDateNavSteps,
  assembleDateScript,
} = await import(pathToFileURL(resolve(shared, "mstr-date-template.ts")).href);
const { skillGeneratedBy } = await import(
  pathToFileURL(resolve(shared, "script-gen-skill.ts")).href
);

const raw = readFileSync(0, "utf8");
const inp = JSON.parse(raw || "{}");
const scenario = inp.scenario || {};
const existing = inp.existing_script || null;
const target = inp.target === "reference" ? "reference" : "main";
const isRef = target === "reference";
const reportUrl = normalizeReportUrl(String(inp.report_url || ""));

async function tryOrder() {
  if (isTrendCheckScenario(scenario, existing)) {
    try {
      const code = await assembleTrendCheckScript({
        reportUrl,
        chartTitle: parseTrendChartTitle(scenario),
        timeGrain: parseTrendTimeGrain(scenario, target),
        navSteps: parseTrendNavSteps(scenario),
      });
      const v = validateAssembledScript(code);
      if (v.ok) {
        return {
          kind: "trend_check",
          generated_by: skillGeneratedBy("trend_check"),
          code,
          meta: { kpi_labels: [`${TREND_CHECK_KPI} Weekly`, `${TREND_CHECK_KPI} Monthly`, `${TREND_CHECK_KPI} Quarterly`] },
        };
      }
    } catch (e) {
      /* Deno falls through when assemble throws */
    }
  }
  if (isRecordCountScenario(scenario)) {
    const subTabs = parseSubTabs(scenario);
    if (subTabs.length > 0) {
      const reportName = String(scenario.reports?.name || "").trim().toLowerCase();
      const navSteps = sanitizeRecordCountNavSteps(parseGridNavSteps(scenario), subTabs).filter(
        (step) => !reportName || step.trim().toLowerCase() !== reportName,
      );
      const code = await assembleRecordCountScript({ reportUrl, navSteps, subTabs });
      const v = validateAssembledScript(code);
      if (v.ok) {
        return { kind: "record_count", generated_by: skillGeneratedBy("record_count"), code };
      }
    }
  }
  if (isGridScenario(scenario, existing)) {
    const gridTitle = parseGridTitle(scenario);
    const timeGrain = parseGridTimeGrain(scenario, target);
    const tolKeys = Object.keys(existing?.assertion_spec?.kpi_tolerances || {}).filter(Boolean);
    const kpiFromSpec = Array.isArray(existing?.assertion_spec?.kpis)
      ? existing.assertion_spec.kpis.map((k) => String(k?.label || k?.name || k || "").trim()).find(Boolean)
      : "";
    const fromTitle = String(scenario?.title || "").replace(/\s+[–—-].*$/, "").trim();
    const kpiLabel = tolKeys[0] || kpiFromSpec || fromTitle || gridTitle || "Grid";
    const code = assembleGridScript({
      reportUrl,
      gridTitle,
      navSteps: parseGridNavSteps(scenario),
      expectedColumns: parseGridColumns(scenario, existing, gridTitle),
      timeGrain,
      kpiLabel,
    });
    const v = validateAssembledScript(code);
    if (v.ok) {
      return { kind: "geography_grid", generated_by: skillGeneratedBy("geography_grid"), code };
    }
  }
  if (isKpiScenario(scenario, existing, isRef)) {
    const code = assembleKpiScript({
      reportUrl,
      kpiLabels: parseKpiLabels(scenario, existing, false),
      navSteps: parseKpiNavSteps(scenario, []),
    });
    const v = validateAssembledScript(code);
    if (v.ok) {
      return { kind: "kpi", generated_by: skillGeneratedBy("kpi"), code };
    }
  }
  if (isChartScenario(scenario, existing)) {
    try {
      const code = await assembleChartScript({
        reportUrl,
        chartTitle: parseChartTitle(scenario),
        timeGrain: parseChartTimeGrain(scenario, target),
        navSteps: parseChartNavSteps(scenario),
      });
      const v = validateAssembledScript(code);
      if (v.ok) {
        return { kind: "chart_show_data", generated_by: skillGeneratedBy("chart_show_data"), code };
      }
    } catch (_) {}
  }
  if (isDateScenario(scenario, existing)) {
    const code = assembleDateScript({
      reportUrl,
      dateLabels: parseDateLabels(scenario, existing),
      navSteps: parseDateNavSteps(scenario, []),
    });
    const v = validateAssembledScript(code);
    if (v.ok) {
      return { kind: "date_refresh", generated_by: skillGeneratedBy("date_refresh"), code };
    }
  }
  return null;
}

const hit = await tryOrder();
if (!hit) {
  process.stdout.write(JSON.stringify({ ok: true, kind: null, generated_by: null, code: null }));
} else {
  const code = String(hit.code || "").replace(/\r\n/g, "\n").replace(/\r/g, "\n");
  process.stdout.write(
    JSON.stringify({
      ok: true,
      kind: hit.kind,
      generated_by: hit.generated_by,
      code,
      meta: hit.meta || null,
    }),
  );
}
