/**
 * Dev-only: emit Python assembler skeleton strings under backend_py/.../templates/generated/.
 * Run: node --experimental-strip-types scripts/extract-mstr-assembler-skeletons.mjs
 */
import { writeFileSync, mkdirSync } from "node:fs";
import { resolve, dirname } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { readFileSync } from "node:fs";

const __dirname = dirname(fileURLToPath(import.meta.url));
const ROOT = resolve(__dirname, "..");
const OUT = resolve(ROOT, "backend_py/src/rtb_backend/script_gen/templates/generated");

globalThis.Deno = {
  readTextFile: async (url) =>
    readFileSync(fileURLToPath(url instanceof URL ? url : pathToFileURL(String(url))), "utf8"),
};

const { assembleKpiScript } = await import(
  pathToFileURL(resolve(ROOT, "supabase/functions/_shared/mstr-overview-template.ts")).href
);
const { assembleGridScript } = await import(
  pathToFileURL(resolve(ROOT, "supabase/functions/_shared/mstr-grid-template.ts")).href
);
const { assembleDateScript } = await import(
  pathToFileURL(resolve(ROOT, "supabase/functions/_shared/mstr-date-template.ts")).href
);

const MARK_URL = "@@RTB_URL@@";
const MARK_NAV = "@@RTB_NAV@@";
const MARK_KPI = "@@RTB_KPI@@";
const MARK_GRID_TITLE = "@@RTB_GRID_TITLE@@";
const MARK_COLS = "@@RTB_COLS@@";
const MARK_GRAIN = "@@RTB_GRAIN@@";
const MARK_KPI_LABEL = "@@RTB_KPI_LABEL@@";
const MARK_DATE = "@@RTB_DATE@@";

function writePySkeleton(file, body) {
  const header = `"""Auto-generated from TS assemblers — do not edit. Re-run scripts/extract-mstr-assembler-skeletons.mjs."""
from __future__ import annotations

`;
  writeFileSync(resolve(OUT, file), header + body, "utf8");
}

mkdirSync(OUT, { recursive: true });

const kpiSk = assembleKpiScript({
  reportUrl: MARK_URL,
  kpiLabels: [MARK_KPI],
  navSteps: [MARK_NAV],
});
writePySkeleton(
  "kpi_skeleton.py",
  `MARK_URL = ${JSON.stringify(MARK_URL)}
MARK_NAV = ${JSON.stringify(MARK_NAV)}
MARK_KPI = ${JSON.stringify(MARK_KPI)}
SKELETON: str = ${JSON.stringify(kpiSk)}
`,
);

const gridSk = assembleGridScript({
  reportUrl: MARK_URL,
  gridTitle: MARK_GRID_TITLE,
  navSteps: [MARK_NAV],
  expectedColumns: [MARK_COLS],
  timeGrain: MARK_GRAIN,
  kpiLabel: MARK_KPI_LABEL,
});
writePySkeleton(
  "grid_skeleton.py",
  `MARK_URL = ${JSON.stringify(MARK_URL)}
MARK_NAV = ${JSON.stringify(MARK_NAV)}
MARK_GRID_TITLE = ${JSON.stringify(MARK_GRID_TITLE)}
MARK_COLS = ${JSON.stringify(MARK_COLS)}
MARK_GRAIN = ${JSON.stringify(MARK_GRAIN)}
MARK_KPI_LABEL = ${JSON.stringify(MARK_KPI_LABEL)}
SKELETON: str = ${JSON.stringify(gridSk)}
`,
);

const dateSk = assembleDateScript({
  reportUrl: MARK_URL,
  dateLabels: [MARK_DATE],
  navSteps: [MARK_NAV],
});
writePySkeleton(
  "date_skeleton.py",
  `MARK_URL = ${JSON.stringify(MARK_URL)}
MARK_NAV = ${JSON.stringify(MARK_NAV)}
MARK_DATE = ${JSON.stringify(MARK_DATE)}
SKELETON: str = ${JSON.stringify(dateSk)}
`,
);

console.log("Wrote skeletons to", OUT);