/**
 * Y5: Generate KPI extract golden fixtures from the real FE module
 * ``src/lib/extractKpisFromRun.ts`` (via vitest-compatible dynamic import through tsx/esbuild).
 *
 *   node --experimental-strip-types scripts/generate-kpi-extract-fixtures.mjs
 * or: npx vitest run src/lib/extractKpisFromRun.fixtures.test.ts
 */
import { writeFileSync, mkdirSync } from "node:fs";
import { resolve, dirname } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { createRequire } from "node:module";

const __dirname = dirname(fileURLToPath(import.meta.url));
const outDir = resolve(__dirname, "../backend_py/tests/fixtures/kpi_extract");
mkdirSync(outDir, { recursive: true });

// Prefer vitest path: this script embeds cases; FE module loaded via relative import after build.
// For Node without TS loader, duplicate call through dynamic import of compiled-free .ts with strip-types.
const modPath = resolve(__dirname, "../src/lib/extractKpisFromRun.ts");

let extractKpisFromRun;
try {
  const mod = await import(pathToFileURL(modPath).href);
  extractKpisFromRun = mod.extractKpisFromRun;
} catch (e) {
  console.error(
    "Could not import extractKpisFromRun.ts directly. Run instead:\n" +
      "  npx vitest run src/lib/extractKpisFromRun.fixtures.test.ts\n",
    e.message,
  );
  process.exit(1);
}

const cases = {
  nested_kpis: {
    extracted: { result: { kpis: { NRx: 12, TRx: 34 } } },
  },
  combo_merge: {
    extracted: {
      result: {
        "Team / Brand": { NRx: 1 },
        "Team / Brand2": { TRx: 2 },
      },
    },
  },
  noise_filtered: {
    extracted: {
      result: {
        ok: true,
        error: null,
        filters_applied: { Team: "A" },
        NRx: 99,
        screenshot_b64: "AAAA",
      },
    },
  },
};

for (const [name, input] of Object.entries(cases)) {
  const out = extractKpisFromRun(input);
  writeFileSync(
    resolve(outDir, `${name}.json`),
    JSON.stringify({ input, expected: out }, null, 2) + "\n",
  );
}
console.log("wrote", outDir);
