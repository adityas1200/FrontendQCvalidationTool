/**
 * Extract Deno agent-scripts LLM system + UI notes into Python assets (cite L573–L1417).
 * Run: node scripts/extract-scripts-llm-prompt.mjs
 */
import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const root = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const src = readFileSync(resolve(root, "supabase/functions/agent-scripts/index.ts"), "utf8");
const skill = readFileSync(resolve(root, "supabase/functions/_shared/script-gen-skill.ts"), "utf8");

const skillMatch = skill.match(
  /export const SCRIPT_GEN_SKILL_LLM_BLOCK = `([\s\S]*?)`;/,
);
if (!skillMatch) throw new Error("SCRIPT_GEN_SKILL_LLM_BLOCK not found");
const skillBlock = skillMatch[1];

const sysStart = src.indexOf("const sys = `You generate Playwright scripts");
if (sysStart < 0) throw new Error("sys prompt start not found");
const sysBodyStart = src.indexOf("`", sysStart) + 1;
const sysEndMarker = "`;\r\n    // Extract ONLY UI-related";
const sysEndMarkerLf = "`;\n    // Extract ONLY UI-related";
let sysEnd = src.indexOf(sysEndMarker, sysBodyStart);
if (sysEnd < 0) sysEnd = src.indexOf(sysEndMarkerLf, sysBodyStart);
if (sysEnd < 0) throw new Error("sys prompt end not found");
let sysTpl = src.slice(sysBodyStart, sysEnd);
sysTpl = sysTpl.replace("${SCRIPT_GEN_SKILL_LLM_BLOCK}", skillBlock);

function extractConst(name, endMarkers) {
  const start = src.indexOf(`const ${name} = \``);
  if (start < 0) throw new Error(`${name} start not found`);
  const body = src.indexOf("`", start) + 1;
  let end = -1;
  for (const m of endMarkers) {
    end = src.indexOf(m, body);
    if (end >= 0) break;
  }
  if (end < 0) throw new Error(`${name} end not found`);
  return src.slice(body, end);
}

const uiMain = extractConst("uiContextNoteMain", [
  "`;\r\n\r\n    const uiContextNoteReference",
  "`;\n\n    const uiContextNoteReference",
]);
const uiRef = extractConst("uiContextNoteReference", [
  "`;\r\n\r\n    const uiContextNote =",
  "`;\n\n    const uiContextNote =",
]);

const outDir = resolve(root, "backend_py/src/rtb_backend/script_gen/assets");
mkdirSync(outDir, { recursive: true });
writeFileSync(resolve(outDir, "scripts_system_prompt.txt"), sysTpl);
writeFileSync(resolve(outDir, "ui_context_note_main.txt"), uiMain);
writeFileSync(resolve(outDir, "ui_context_note_reference.txt"), uiRef);
console.log(
  JSON.stringify({
    sys_bytes: sysTpl.length,
    ui_main_bytes: uiMain.length,
    ui_ref_bytes: uiRef.length,
    out: outDir,
  }),
);
