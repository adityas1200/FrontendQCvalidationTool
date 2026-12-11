/**
 * Dev-only: verify TS detector+assembler exports match what Python must implement.
 * Writes a manifest JSON listing export names per module (no runtime use).
 */
import { writeFileSync, mkdirSync } from "node:fs";
import { resolve, dirname } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { readFileSync } from "node:fs";

const __dirname = dirname(fileURLToPath(import.meta.url));
const ROOT = resolve(__dirname, "..");
const OUT = resolve(ROOT, "backend_py/src/rtb_backend/script_gen/templates/generated/manifest.json");

globalThis.Deno = {
  readTextFile: async (url) =>
    readFileSync(fileURLToPath(url instanceof URL ? url : pathToFileURL(String(url))), "utf8"),
};

const modules = [
  "../supabase/functions/_shared/mstr-nav-parse.ts",
  "../supabase/functions/_shared/mstr-overview-template.ts",
  "../supabase/functions/_shared/mstr-chart-template.ts",
  "../supabase/functions/_shared/mstr-trend-check-template.ts",
  "../supabase/functions/_shared/mstr-grid-template.ts",
  "../supabase/functions/_shared/mstr-record-count-template.ts",
  "../supabase/functions/_shared/mstr-date-template.ts",
];

const manifest = {};
for (const rel of modules) {
  const mod = await import(pathToFileURL(resolve(ROOT, rel)).href);
  manifest[rel] = Object.keys(mod).filter((k) => typeof mod[k] === "function").sort();
}
mkdirSync(dirname(OUT), { recursive: true });
writeFileSync(OUT, JSON.stringify(manifest, null, 2), "utf8");
console.log("wrote", OUT);