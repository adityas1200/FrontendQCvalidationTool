/**
 * Golden fixtures for Python MSTR script-gen parity (#9b / G1).
 * Imports REAL Deno shared modules (Node --experimental-strip-types).
 *
 * Run: node --experimental-strip-types scripts/gen-mstr-template-fixtures.mjs
 * Writes: backend_py/tests/fixtures/mstr_template_parity.json
 */
import { readFileSync, writeFileSync, mkdirSync } from "node:fs";
import { resolve, dirname } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const __dirname = dirname(fileURLToPath(import.meta.url));
const ROOT = resolve(__dirname, "..");

// Chart reference loader uses Deno.readTextFile — polyfill for Node.
globalThis.Deno = {
  readTextFile: async (url) =>
    readFileSync(fileURLToPath(url instanceof URL ? url : pathToFileURL(String(url))), "utf8"),
};

const {
  assembleKpiScript,
  isKpiScenario,
  normalizeReportUrl,
  parseKpiLabels,
  parseKpiNavSteps,
} = await import("../supabase/functions/_shared/mstr-overview-template.ts");

const {
  assembleGridScript,
  isGridScenario,
  isRecordCountScenario,
  parseGridColumns,
  parseGridNavSteps,
  parseGridTimeGrain,
  parseGridTitle,
  parseSubTabs,
} = await import("../supabase/functions/_shared/mstr-grid-template.ts");

const {
  assembleRecordCountScript,
  sanitizeRecordCountNavSteps,
} = await import("../supabase/functions/_shared/mstr-record-count-template.ts");

const {
  assembleChartScript,
  isChartScenario,
  parseChartNavSteps,
  parseChartTimeGrain,
  parseChartTitle,
  validateAssembledScript,
} = await import("../supabase/functions/_shared/mstr-chart-template.ts");

const {
  TREND_CHECK_KPI,
  assembleTrendCheckScript,
  isTrendCheckScenario,
  parseTrendChartTitle,
  parseTrendNavSteps,
  parseTrendTimeGrain,
} = await import("../supabase/functions/_shared/mstr-trend-check-template.ts");

const {
  assembleDateScript,
  isDateScenario,
  parseDateLabels,
  parseDateNavSteps,
} = await import("../supabase/functions/_shared/mstr-date-template.ts");

const { skillGeneratedBy } = await import("../supabase/functions/_shared/script-gen-skill.ts");

const RAW_REPORT_URL =
  "https://mstr.example.com/MicroStrategyLibrary/app/ABC/123?continue=1&prompt=true";

function baseScenario(overrides = {}) {
  return {
    title: "",
    description: "",
    type: "standard",
    reports: {
      name: "Brand Performance",
      url: RAW_REPORT_URL,
    },
    ...overrides,
  };
}

function existingScript(overrides = {}) {
  return {
    playwright_code: "",
    assertion_spec: {},
    ...overrides,
  };
}

/**
 * Mirror agent-scripts tryWorkingTemplates (L277–L514) — same order and guards.
 */
async function resolveTemplateHit(scenario, existing = existingScript(), target = "main") {
  const isReferenceTarget = target === "reference";
  const primaryUrl = scenario.reports?.url || "";
  const targetUrl = primaryUrl;

  if (isTrendCheckScenario(scenario, existing)) {
    try {
      const playwright_code = await assembleTrendCheckScript({
        reportUrl: normalizeReportUrl(targetUrl),
        chartTitle: parseTrendChartTitle(scenario),
        timeGrain: parseTrendTimeGrain(scenario, isReferenceTarget ? "reference" : "main"),
        navSteps: parseTrendNavSteps(scenario),
      });
      const v = validateAssembledScript(playwright_code);
      if (v.ok) {
        return {
          kind: "trend_check",
          generated_by: skillGeneratedBy("trend_check"),
          code: playwright_code,
        };
      }
    } catch (e) {
      // Deno logs and falls through to the next template (agent-scripts L311–319).
    }
  }

  if (isRecordCountScenario(scenario)) {
    const parsedNavSteps = parseGridNavSteps(scenario);
    const subTabs = parseSubTabs(scenario);
    if (subTabs.length > 0) {
      const reportName = String(scenario.reports?.name || "").trim().toLowerCase();
      const navSteps = sanitizeRecordCountNavSteps(parsedNavSteps, subTabs).filter(
        (step) => !reportName || step.trim().toLowerCase() !== reportName,
      );
      const playwright_code = await assembleRecordCountScript({
        reportUrl: normalizeReportUrl(targetUrl),
        navSteps,
        subTabs,
      });
      const v = validateAssembledScript(playwright_code);
      if (v.ok) {
        return {
          kind: "record_count",
          generated_by: skillGeneratedBy("record_count"),
          code: playwright_code,
        };
      }
    }
  }

  if (isGridScenario(scenario, existing)) {
    const gridTitle = parseGridTitle(scenario);
    const timeGrain = parseGridTimeGrain(scenario, isReferenceTarget ? "reference" : "main");
    const tolKeys = Object.keys(existing?.assertion_spec?.kpi_tolerances || {}).filter(Boolean);
    const kpiFromSpec = Array.isArray(existing?.assertion_spec?.kpis)
      ? existing.assertion_spec.kpis
          .map((k) => String(k?.label || k?.name || k || "").trim())
          .find(Boolean)
      : "";
    const fromTitle = String(scenario?.title || "").replace(/\s+[–—-].*$/, "").trim();
    const kpiLabel = tolKeys[0] || kpiFromSpec || fromTitle || gridTitle || "Grid";
    const navSteps = parseGridNavSteps(scenario);
    const playwright_code = assembleGridScript({
      reportUrl: normalizeReportUrl(targetUrl),
      gridTitle,
      navSteps,
      expectedColumns: parseGridColumns(scenario, existing, gridTitle),
      timeGrain,
      kpiLabel,
    });
    const v = validateAssembledScript(playwright_code);
    if (v.ok) {
      return {
        kind: "geography_grid",
        generated_by: skillGeneratedBy("geography_grid"),
        code: playwright_code,
      };
    }
  }

  if (isKpiScenario(scenario, existing, isReferenceTarget)) {
    const kpiLabels = parseKpiLabels(scenario, existing, false);
    const navSteps = parseKpiNavSteps(scenario, []);
    const playwright_code = assembleKpiScript({
      reportUrl: normalizeReportUrl(targetUrl),
      kpiLabels,
      navSteps,
    });
    const v = validateAssembledScript(playwright_code);
    if (v.ok) {
      return {
        kind: "kpi",
        generated_by: skillGeneratedBy("kpi"),
        code: playwright_code,
      };
    }
  }

  if (isChartScenario(scenario, existing)) {
    try {
      const playwright_code = await assembleChartScript({
        reportUrl: normalizeReportUrl(targetUrl),
        chartTitle: parseChartTitle(scenario),
        timeGrain: parseChartTimeGrain(scenario, isReferenceTarget ? "reference" : "main"),
        navSteps: parseChartNavSteps(scenario),
      });
      const v = validateAssembledScript(playwright_code);
      if (v.ok) {
        return {
          kind: "chart_show_data",
          generated_by: skillGeneratedBy("chart_show_data"),
          code: playwright_code,
        };
      }
    } catch {
      /* fall through */
    }
  }

  if (isDateScenario(scenario, existing)) {
    const dateLabels = parseDateLabels(scenario, existing);
    const navSteps = parseDateNavSteps(scenario, []);
    const playwright_code = assembleDateScript({
      reportUrl: normalizeReportUrl(targetUrl),
      dateLabels,
      navSteps,
    });
    const v = validateAssembledScript(playwright_code);
    if (v.ok) {
      return {
        kind: "date_refresh",
        generated_by: skillGeneratedBy("date_refresh"),
        code: playwright_code,
      };
    }
  }

  return null;
}

/** Declared expectations; generator fills report_url / expected_* from resolveTemplateHit. */
const caseDefs = [
  // --- trend_check (≥5) ---
  {
    name: "trend_type_field_falls_through_no_chart",
    kind: null,
    scenario: baseScenario({
      type: "trend",
      title: "Activity Trend",
      description:
        "Show Data on Activity Trend graph. Monthly toggle. Verify consecutive periods.",
    }),
    target: "main",
    note: "isTrendCheckScenario true but assembleTrendCheckScript throws (regex hook); no chart match → LLM",
  },
  {
    name: "trend_consecutive_months_falls_through_to_chart",
    kind: "chart_show_data",
    scenario: baseScenario({
      description:
        "Check consecutive months on Overall Performance chart — no missing month in the time column.",
    }),
    note: "Trend assemble fails; chart_show_data wins",
  },
  {
    name: "trend_missing_quarter_falls_through_to_chart",
    kind: "chart_show_data",
    scenario: baseScenario({
      description: "Detect missing quarter gap in quarterly toggle periods on segment summary chart.",
    }),
  },
  {
    name: "trend_existing_script_marker_no_assemble",
    kind: null,
    scenario: baseScenario({ description: "Generic dashboard validation." }),
    existing_script: existingScript({
      playwright_code: "const x = analyzeTrendContinuity; const y = TREND_CHECK_KPI;",
    }),
    note: "Trend detected from code marker; assemble still fails → miss",
  },
  {
    name: "trend_reference_quarterly_falls_through_to_chart",
    kind: "chart_show_data",
    scenario: baseScenario({
      description:
        "Reference: for Quarterly toggle on Performance Trend Show Data. Main: Monthly toggle.",
    }),
    target: "reference",
  },

  // --- record_count ---
  {
    name: "record_count_single_subtab",
    kind: "record_count",
    scenario: baseScenario({
      title: "'View My HCP List'",
      description:
        "Record count on grid: open Show Data and read Rows count for sub-tab 'View My HCP List'. Navigate to HCP Customer.",
    }),
  },
  {
    name: "record_count_two_subtabs",
    kind: "record_count",
    scenario: baseScenario({
      description:
        "Row count via Show Data for tabs 'Active HCP' and 'Inactive HCP' on the table grid. Sub-tab navigation after filters.",
    }),
  },
  {
    name: "record_count_rows_wording",
    kind: "record_count",
    scenario: baseScenario({
      description: "Count rows in grid using Show Data on 'Target List' sub-tab.",
    }),
  },
  {
    name: "record_count_nav_sanitize",
    kind: "record_count",
    scenario: baseScenario({
      description:
        "Navigate to HCP Customer. Record count Show Data sub-tab 'My Plan'. Visit each tab in grid.",
    }),
  },
  {
    name: "record_count_report_name_filtered_from_nav",
    kind: "record_count",
    scenario: baseScenario({
      reports: { name: "Brand Performance", url: RAW_REPORT_URL },
      description:
        "Record count Show Data on 'Brand Performance' sub-tab — should not re-click report name in NAV_STEPS.",
    }),
  },

  // --- geography_grid ---
  {
    name: "grid_geography_details",
    kind: "geography_grid",
    scenario: baseScenario({
      description:
        "Geography Details grid: extract all grid columns including Area and Employee Name via Show Data.",
    }),
  },
  {
    name: "grid_performance_trend_grid",
    kind: "geography_grid",
    scenario: baseScenario({
      description: "Performance Trend Grid — on-page grid with Monthly toggle and Time Bucket.",
    }),
  },
  {
    name: "grid_crosstab_wording",
    kind: "geography_grid",
    scenario: baseScenario({
      title: "Territory Crosstab",
      description: "Crosstab grid data for Territory ranking — columns NBRx Total, TRx Total.",
    }),
  },
  {
    name: "grid_columns_from_assertion_spec",
    kind: "geography_grid",
    scenario: baseScenario({
      title: "Geography Comparison",
      description: "Geography Comparison grid — crosstab columns Area, Employee Name, NBRx Total.",
    }),
    existing_script: existingScript({
      assertion_spec: {
        kpis: [{ label: "Geography Comparison" }],
        kpi_tolerances: { "Geography Comparison": { pct: 0.01 } },
      },
    }),
  },
  {
    name: "grid_subtab_wording_not_record_count",
    kind: "geography_grid",
    scenario: baseScenario({
      description:
        "Geography Details grid rows with sub tabs layout — extract grid data (not row count).",
    }),
  },

  // --- kpi ---
  {
    name: "kpi_overview_default",
    kind: "kpi",
    scenario: baseScenario({
      title: "Overview",
      description: "Overview screen KPI tiles: NBRx Total, TRx Total, Reach %.",
    }),
  },
  {
    name: "kpi_activity_nav",
    kind: "kpi",
    scenario: baseScenario({
      description:
        "Activity tab KPI pass values — Total HCP Calls, Frequency, Calls to Target (%).",
    }),
  },
  {
    name: "kpi_labels_from_spec",
    kind: "kpi",
    scenario: baseScenario({ title: "Dashboard", description: "Validate KPI tiles." }),
    existing_script: existingScript({
      assertion_spec: {
        kpis: [{ label: "BlinkRx TRx" }, { label: "New Writers" }],
      },
    }),
  },
  {
    name: "kpi_explicit_overview_blob",
    kind: "kpi",
    scenario: baseScenario({
      description: "Open Overview and pass value for numeric KPI tiles on the page.",
    }),
  },
  {
    name: "kpi_activity_keyword",
    kind: "kpi",
    scenario: baseScenario({
      description: "Activity page — KPI tiles for My Plan Reach (%) and Paid Insured Rate.",
    }),
  },

  // --- chart_show_data ---
  {
    name: "chart_show_data_explicit",
    kind: "chart_show_data",
    scenario: baseScenario({
      description: "Overall Performance — Show Data table for Monthly toggle on the line chart.",
    }),
  },
  {
    name: "chart_activity_trend",
    kind: "chart_show_data",
    scenario: baseScenario({
      description: "Activity Trend graph data via Show Data. Weekly toggle.",
    }),
  },
  {
    name: "chart_segment_summary",
    kind: "chart_show_data",
    scenario: baseScenario({
      description: "Segment summary chart Show Data with Quarterly toggle.",
    }),
  },
  {
    name: "chart_from_existing_script",
    kind: "chart_show_data",
    scenario: baseScenario({ description: "Dashboard scrape." }),
    existing_script: existingScript({
      playwright_code: "async function openShowData(){} clickChartTimeGrain(); extractShowDataTable();",
    }),
  },
  {
    name: "chart_performance_weekly",
    kind: "chart_show_data",
    scenario: baseScenario({
      description: "Performance trend weekly graph — chart data extraction.",
    }),
  },

  // --- date_refresh ---
  {
    name: "date_refresh_dates",
    kind: "date_refresh",
    scenario: baseScenario({
      description: "Extract refresh dates for Claims ME and Call Activity WE labels.",
    }),
  },
  {
    name: "date_as_of",
    kind: "date_refresh",
    scenario: baseScenario({
      description: "Validate as-of date and data as of labels on the summary strip.",
    }),
  },
  {
    name: "date_claims_me_sales",
    kind: "date_refresh",
    scenario: baseScenario({
      description: "Date labels: Sales (NBRx) refresh date and Claims ME.",
    }),
  },
  {
    name: "date_from_existing_script",
    kind: "date_refresh",
    scenario: baseScenario({ description: "Screen scrape." }),
    existing_script: existingScript({
      playwright_code: "const DATE_LABELS = ['Claims ME']; extractRefreshDate();",
    }),
  },
  {
    name: "date_refresh_single_label",
    kind: "date_refresh",
    scenario: baseScenario({
      description: "Read refresh date next to Call Activity WE.",
    }),
  },

  // --- precedence (multi-match → first in Deno order) ---
  {
    name: "precedence_trend_over_record_count",
    kind: "record_count",
    scenario: baseScenario({
      type: "trend",
      description:
        "Record count Show Data on 'HCP List' sub-tab AND consecutive month check on Activity Trend chart.",
    }),
    note: "Trend assemble fails; record_count is next match when sub-tab quoted",
  },
  {
    name: "precedence_record_over_grid",
    kind: "record_count",
    scenario: baseScenario({
      description:
        "Geography Details grid AND record count Show Data on 'Active HCP' sub-tab in the table.",
    }),
  },
  {
    name: "precedence_grid_over_kpi",
    kind: "geography_grid",
    scenario: baseScenario({
      description:
        "Overview KPI tiles mentioned but primary task is Geography Details grid with Employee Name column.",
    }),
  },
  {
    name: "precedence_kpi_over_chart",
    kind: "kpi",
    scenario: baseScenario({
      description:
        "Overview KPI pass values: NBRx Total, TRx Total. Extract numeric KPI tiles only.",
    }),
  },
  {
    name: "precedence_chart_over_date",
    kind: "chart_show_data",
    scenario: baseScenario({
      description:
        "Show Data on Performance Trend plus refresh date footnote — extract chart Show Data (Monthly toggle).",
    }),
  },

  // --- no match ---
  {
    name: "no_match_vague",
    kind: null,
    scenario: baseScenario({
      description: "Automate whatever is on the page.",
    }),
  },
  {
    name: "no_match_empty_description",
    kind: null,
    scenario: baseScenario({ description: "" }),
  },
  {
    name: "no_match_custom_extractor",
    kind: null,
    scenario: baseScenario({
      description: "Use a custom DOM walker for the new experimental widget (no KPI/chart/grid/date).",
    }),
  },
  {
    name: "no_match_record_count_without_subtab",
    kind: null,
    scenario: baseScenario({
      description: "Record count on screen but no quoted sub-tab name in title or description.",
    }),
  },
  {
    name: "no_match_sql_only",
    kind: null,
    scenario: baseScenario({
      type: "warehouse",
      description: "Compare warehouse SQL only — no browser scrape template.",
    }),
  },
];

const errors = [];
const built = [];

for (const def of caseDefs) {
  const existing = def.existing_script ?? existingScript();
  const target = def.target || "main";
  const scenario = def.scenario;
  const report_url = normalizeReportUrl(scenario.reports?.url || "");

  let hit = null;
  try {
    hit = await resolveTemplateHit(scenario, existing, target);
  } catch (e) {
    errors.push({ name: def.name, phase: "resolve", error: String(e?.message || e) });
  }

  const expectedKind = def.kind;
  const actualKind = hit?.kind ?? null;
  if (expectedKind !== actualKind) {
    errors.push({
      name: def.name,
      phase: "kind_mismatch",
      expected: expectedKind,
      actual: actualKind,
    });
  }

  const row = {
    name: def.name,
    kind: expectedKind,
    scenario,
    target,
    report_url,
    ...(def.note ? { note: def.note } : {}),
    ...(def.existing_script ? { existing_script: existing } : {}),
  };

  if (hit && expectedKind) {
    row.expected_generated_by = hit.generated_by;
    row.expected_code = hit.code;
  } else if (expectedKind === null) {
    row.expected_generated_by = null;
  } else {
    errors.push({
      name: def.name,
      phase: "missing_expected_code",
      note: "Detector matched but assemble/validate failed",
    });
  }

  built.push(row);
}

const counts = {};
for (const c of built) {
  const k = c.kind ?? "no_match";
  counts[k] = (counts[k] || 0) + 1;
}

const out = {
  generator: "scripts/gen-mstr-template-fixtures.mjs",
  deno_cite: "supabase/functions/agent-scripts/index.ts L277-L514",
  trend_check_kpi: TREND_CHECK_KPI,
  warnings: [
    "assembleTrendCheckScript currently throws extractChartAfterGrain hook not found against references/browserless-chart-showdata.js (regex stops at inner };). Trend scenarios therefore fall through to later templates in these goldens.",
  ],
  generated_at: new Date().toISOString(),
  counts_by_kind: counts,
  errors,
  cases: built,
};

const destDir = resolve(ROOT, "backend_py/tests/fixtures");
mkdirSync(destDir, { recursive: true });
const dest = resolve(destDir, "mstr_template_parity.json");
writeFileSync(dest, JSON.stringify(out, null, 2) + "\n", "utf8");

console.log("wrote", built.length, "cases →", dest);
console.log("counts_by_kind:", JSON.stringify(counts));
if (errors.length) {
  console.error("errors:", JSON.stringify(errors, null, 2));
  process.exitCode = 1;
}