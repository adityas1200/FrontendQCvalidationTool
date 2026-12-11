import { readFileSync, writeFileSync, mkdirSync } from "node:fs";
import { resolve } from "node:path";

const ts = readFileSync(
  resolve("supabase/functions/_shared/mstr-trend-check-template.ts"),
  "utf8",
);
const start = ts.indexOf("const TREND_CONTINUITY_HELPER = `");
const end = ts.indexOf("`;", start + 30);
const body = ts.slice(start + "const TREND_CONTINUITY_HELPER = `".length, end);
const outDir = resolve("backend_py/src/rtb_backend/script_gen/templates/assets");
mkdirSync(outDir, { recursive: true });
writeFileSync(resolve(outDir, "trend_continuity_helper.js.snippet"), body, "utf8");
console.log("wrote snippet", body.length);