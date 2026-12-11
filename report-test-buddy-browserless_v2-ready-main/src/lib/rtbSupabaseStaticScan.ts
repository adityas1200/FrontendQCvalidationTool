import { readdirSync, readFileSync, statSync } from "node:fs";
import { join, relative } from "node:path";
import {
  RTB_SUPABASE_ACTION_ALLOWLIST,
  type RtbSupabaseAllowEntry,
} from "./rtbSupabaseAllowlist";

export type ScanHit = {
  file: string;
  line: number;
  /** Character offset in EOL-normalized source (for mode lookup). */
  index: number;
  kind: RtbSupabaseAllowEntry["kind"];
  name: string;
  snippet: string;
};

export type ClassifiedHit = ScanHit & {
  ok: boolean;
  via: "supabase-only-file" | "supabase-region" | "allowlist" | "leak";
  detail?: string;
};

/** Files never mounted (or never used for data) under RtbRoutes. */
export const SUPABASE_ONLY_FILES = new Set([
  "src/pages/Checks.tsx",
  "src/pages/Tests.tsx",
  "src/pages/NotFound.tsx",
  "src/pages/Index.tsx",
  "src/pages/NoAccess.tsx",
  "src/integrations/supabase/client.ts",
  "src/integrations/supabase/types.ts",
  // Helpers only reached from !rtb / else branches in migrated pages (see inventory).
  "src/lib/deleteEntities.ts",
  "src/lib/duplicateEntities.ts",
  "src/lib/exportScreensExcel.ts",
  "src/lib/applyScope.ts",
  "src/lib/canonicalScript.ts",
  "src/lib/latestTestResults.ts",
  "src/lib/runTestResults.ts",
]);

/** Helper modules whose I/O exports must not be called from rtb / shared paths. */
export const SUPABASE_ONLY_HELPER_FILES = [
  "src/lib/deleteEntities.ts",
  "src/lib/duplicateEntities.ts",
  "src/lib/exportScreensExcel.ts",
  "src/lib/applyScope.ts",
  "src/lib/canonicalScript.ts",
  "src/lib/latestTestResults.ts",
  "src/lib/runTestResults.ts",
] as const;

const CALL_RE =
  /\b(?:supabase\s*\.\s*(from|rpc|storage|channel|auth)\b|invokeFunction\s*\()/g;

function walkTsFiles(dir: string, out: string[] = []): string[] {
  for (const name of readdirSync(dir)) {
    if (name === "node_modules" || name === "dist") continue;
    const p = join(dir, name);
    const st = statSync(p);
    if (st.isDirectory()) walkTsFiles(p, out);
    else if (/\.(ts|tsx)$/.test(name)) out.push(p);
  }
  return out;
}

/** Blank out comments/strings; keep newlines so line numbers stay aligned. */
export function maskCommentsAndStrings(src: string): string {
  let out = "";
  let i = 0;
  while (i < src.length) {
    const c = src[i];
    const n = src[i + 1];

    // line comment
    if (c === "/" && n === "/") {
      out += "  ";
      i += 2;
      while (i < src.length && src[i] !== "\n") {
        out += " ";
        i++;
      }
      continue;
    }
    // block comment
    if (c === "/" && n === "*") {
      out += "  ";
      i += 2;
      while (i < src.length && !(src[i] === "*" && src[i + 1] === "/")) {
        out += src[i] === "\n" ? "\n" : " ";
        i++;
      }
      if (i < src.length) {
        out += "  ";
        i += 2;
      }
      continue;
    }
    // strings
    if (c === "'" || c === '"' || c === "`") {
      const quote = c;
      out += " ";
      i++;
      while (i < src.length) {
        if (src[i] === "\\") {
          out += "  ";
          i += 2;
          continue;
        }
        if (src[i] === "\n") {
          out += "\n";
          i++;
          // template literals may span lines; keep going for `
          if (quote !== "`") break;
          continue;
        }
        if (src[i] === quote) {
          out += " ";
          i++;
          break;
        }
        // ${ in template — leave expression unmasked for brace tracking of rtb checks inside templates? rare; mask as spaces
        if (quote === "`" && src[i] === "$" && src[i + 1] === "{") {
          out += "  ";
          i += 2;
          let depth = 1;
          while (i < src.length && depth > 0) {
            if (src[i] === "{") depth++;
            else if (src[i] === "}") depth--;
            out += src[i] === "\n" ? "\n" : " ";
            i++;
          }
          continue;
        }
        out += " ";
        i++;
      }
      continue;
    }
    out += c;
    i++;
  }
  return out;
}

function lineOfIndex(src: string, index: number): number {
  let line = 1;
  for (let i = 0; i < index && i < src.length; i++) {
    if (src[i] === "\n") line++;
  }
  return line;
}

function extractName(
  masked: string,
  orig: string,
  kind: string,
  matchIndex: number,
): string {
  if (kind === "auth" || kind === "storage" || kind === "channel") return kind;
  const slice = orig.slice(matchIndex, matchIndex + 200);
  const m = slice.match(/\(\s*["'`]([^"'`]+)["'`]/);
  if (m) return m[1];
  // dynamic: invokeFunction(actionPath / invokeFunction(name
  if (kind === "invokeFunction") return "*";
  const m2 = masked.slice(matchIndex, matchIndex + 120).match(/\(\s*([A-Za-z_][\w]*)/);
  if (m2) return "*"; // variable arg
  return "*";
}

/** Normalize EOL so brace/line maps stay aligned on Windows checkouts. */
export function normalizeEol(src: string): string {
  return src.replace(/\r\n/g, "\n").replace(/\r/g, "\n");
}

export function findHits(fileRel: string, orig: string): ScanHit[] {
  const src = normalizeEol(orig);
  const masked = maskCommentsAndStrings(src);
  const hits: ScanHit[] = [];
  CALL_RE.lastIndex = 0;
  let m: RegExpExecArray | null;
  while ((m = CALL_RE.exec(masked)) !== null) {
    const kind = (m[1] || "invokeFunction") as ScanHit["kind"];
    const name = extractName(masked, src, kind, m.index);
    const line = lineOfIndex(src, m.index);
    const snippet = src.split("\n")[line - 1]?.trim().slice(0, 120) || "";
    hits.push({ file: fileRel, line, index: m.index, kind, name, snippet });
  }
  return hits;
}

/**
 * For each character index, mode:
 *  0 = unknown / shared
 *  1 = supabase-only region (reachable only when !rtb)
 *  2 = rtb region
 *
 * Recognizes: if (rtb)/if (!rtb) blocks, else after rtb, early `if (rtb) throw|return`,
 * code after a closed `if (rtb) { ... }` at the same depth (early-return style),
 * enabled:!rtb queryFn bodies, SupabaseAuthProvider, SupabaseRoutes.
 */
export function buildModeMap(masked: string): Uint8Array {
  const modes = new Uint8Array(masked.length);
  type Frame = { mode: 0 | 1 | 2; depth: number; isRtbIf: boolean };
  const stack: Frame[] = [{ mode: 0, depth: 0, isRtbIf: false }];
  let i = 0;
  let braceDepth = 0;
  let pendingMode: 0 | 1 | 2 = 0;
  let pendingIsRtbIf = false;
  /** After `if (rtb) { ... }` closes, siblings until parent `}` are treated as sb. */
  let softSbDepth: number | null = null;

  const setModeRange = (from: number, to: number, mode: 1 | 2) => {
    for (let j = from; j < to && j < modes.length; j++) modes[j] = mode;
  };

  const markFunctionBody = (fnRe: RegExp) => {
    const sap = masked.search(fnRe);
    if (sap < 0) return;
    // Skip param destructuring `{ children }` — find `) {` that opens the body.
    const afterName = masked.slice(sap);
    const bodyOpen = afterName.search(/\)\s*\{/);
    if (bodyOpen < 0) return;
    const j = sap + bodyOpen + afterName.slice(bodyOpen).indexOf("{");
    let d = 0;
    for (let k = j; k < masked.length; k++) {
      if (masked[k] === "{") d++;
      else if (masked[k] === "}") {
        d--;
        if (d === 0) {
          setModeRange(j, k + 1, 1);
          return;
        }
      }
    }
  };

  while (i < masked.length) {
    // enabled: !rtb / enabled: open && !rtb → remainder of this object literal is sb
    if (masked.startsWith("enabled", i)) {
      const win = masked.slice(i, i + 64).replace(/\s+/g, "");
      if (
        win.startsWith("enabled:") &&
        (win.includes("!rtb") || win.includes("!isRtbAuth()"))
      ) {
        softSbDepth = braceDepth;
      }
    }

    if (masked.startsWith("if", i) && !/[A-Za-z0-9_]/.test(masked[i + 2] || " ")) {
      const after = masked.slice(i, i + 140);
      const compact = after.replace(/\s+/g, "");

      // if (rtb) / if (rtb && …) throw|return  (no brace) → rest of block is sb
      if (
        /\bif\s*\(\s*(?:rtb|isRtbAuth\s*\(\s*\))(?:\s*[&|?][^)]*)?\)\s*(?:throw|return)\b/.test(after)
      ) {
        let j = i;
        while (j < masked.length && masked[j] !== ";" && masked[j] !== "\n") j++;
        const start = j + 1;
        let d = braceDepth;
        for (let k = start; k < masked.length; k++) {
          if (masked[k] === "{") d++;
          if (masked[k] === "}") {
            if (d === braceDepth) break;
            d--;
          }
          modes[k] = 1;
        }
        i++;
        continue;
      }

      const isRtbCond =
        compact.startsWith("if(rtb)") ||
        compact.startsWith("if(isRtbAuth())") ||
        compact.startsWith("if(rtb||") ||
        compact.startsWith("if(rtb&&") ||
        compact.startsWith("if(isRtbAuth()||") ||
        compact.startsWith("if(isRtbAuth()&&");
      const isNotRtbCond =
        compact.startsWith("if(!rtb)") || compact.startsWith("if(!isRtbAuth())");

      if (isRtbCond || isNotRtbCond) {
        // Only open a mode block when `{` follows the condition.
        if (/\bif\s*\([^)]*\)\s*\{/.test(after)) {
          pendingMode = isRtbCond ? 2 : 1;
          pendingIsRtbIf = isRtbCond;
          if (isRtbCond) softSbDepth = null;
        }
        // else: single-statement if — paired `else` handler marks the !rtb arm
      }
    }

    if (masked.startsWith("else", i) && !/[A-Za-z0-9_]/.test(masked[i + 4] || " ")) {
      // else { … }  OR  else await supabase… (no brace)
      const elseAfter = masked.slice(i, i + 120);
      if (/^else\s*\{/.test(elseAfter)) {
        pendingMode = 1;
        pendingIsRtbIf = false;
        softSbDepth = null;
      } else if (/^else\s+(?!if\b)/.test(elseAfter)) {
        // single-statement else — mark until `;`
        let j = i + 4;
        while (j < masked.length && /\s/.test(masked[j])) j++;
        const start = j;
        while (j < masked.length && masked[j] !== ";") j++;
        for (let k = start; k <= j && k < modes.length; k++) modes[k] = 1;
        softSbDepth = null;
        i = j + 1; // skip past the `;`
        continue;
      }
    }

    if (masked[i] === "{") {
      braceDepth++;
      stack.push({
        mode: pendingMode,
        depth: braceDepth,
        isRtbIf: pendingIsRtbIf,
      });
      pendingMode = 0;
      pendingIsRtbIf = false;
    } else if (masked[i] === "}") {
      const top = stack[stack.length - 1];
      const closedRtbIf = top && top.depth === braceDepth && top.isRtbIf;
      if (stack.length > 1 && top.depth === braceDepth) stack.pop();
      braceDepth = Math.max(0, braceDepth - 1);
      if (closedRtbIf) {
        // Code after `if (rtb) { ... }` at this depth is the !rtb fallthrough path.
        softSbDepth = braceDepth;
      }
      if (softSbDepth !== null && braceDepth < softSbDepth) softSbDepth = null;
      pendingMode = 0;
      pendingIsRtbIf = false;
    }

    let m: 0 | 1 | 2 = 0;
    for (let s = stack.length - 1; s >= 0; s--) {
      if (stack[s].mode !== 0) {
        m = stack[s].mode;
        break;
      }
    }
    if (m === 0 && softSbDepth !== null && braceDepth >= softSbDepth) m = 1;
    if (m !== 0) modes[i] = m;
    i++;
  }

  markFunctionBody(/function\s+SupabaseAuthProvider\b/);
  markFunctionBody(/function\s+SupabaseRoutes\b/);

  // Module/nested functions that never mention rtb/isRtbAuth are supabase-only
  // helpers (only reachable from !rtb callers). Skip React components that use hooks
  // with rtb by requiring no rtb token inside the function body.
  markRtbFreeFunctionBodies(masked, modes);

  // useQuery/useMutation objects with enabled: …!rtb… — mark whole config as sb
  // (handles queryFn listed before enabled).
  markEnabledNotRtbConfigs(masked, modes);

  return modes;
}

/** Mark `useQuery({…})` / `useMutation({…})` configs that disable under rtb. */
function markEnabledNotRtbConfigs(masked: string, modes: Uint8Array) {
  const re = /use(?:Query|Mutation)\s*\(\s*\{/g;
  let m: RegExpExecArray | null;
  while ((m = re.exec(masked)) !== null) {
    const open = masked.indexOf("{", m.index);
    if (open < 0) continue;
    let d = 0;
    let end = -1;
    for (let k = open; k < masked.length; k++) {
      if (masked[k] === "{") d++;
      else if (masked[k] === "}") {
        d--;
        if (d === 0) {
          end = k;
          break;
        }
      }
    }
    if (end < 0) continue;
    const body = masked.slice(open, end + 1).replace(/\s+/g, "");
    if (!body.includes("enabled:") || !(body.includes("!rtb") || body.includes("!isRtbAuth()"))) {
      continue;
    }
    for (let k = open; k <= end; k++) modes[k] = 1;
  }
}

/** Mark `{...}` bodies of functions that contain zero `rtb` / `isRtbAuth` tokens as sb. */
function markRtbFreeFunctionBodies(masked: string, modes: Uint8Array) {
  const starts: number[] = [];
  const fnRe =
    /(?:async\s+)?function\s+[A-Za-z_][\w]*\s*\(|(?:const|let)\s+[A-Za-z_][\w]*\s*=\s*(?:async\s*)?(?:\(|[A-Za-z_])/g;
  let m: RegExpExecArray | null;
  while ((m = fnRe.exec(masked)) !== null) starts.push(m.index);

  for (const start of starts) {
    const after = masked.slice(start);
    // Body: `) {` / `): T {` / `) => {` / `=> {`
    const bodyOpenRel = after.search(/\)\s*(?::\s*[^{=;]+)?\s*\{|=>\s*\{/);
    if (bodyOpenRel < 0) continue;
    const j = start + bodyOpenRel + after.slice(bodyOpenRel).indexOf("{");
    let d = 0;
    let end = -1;
    for (let k = j; k < masked.length; k++) {
      if (masked[k] === "{") d++;
      else if (masked[k] === "}") {
        d--;
        if (d === 0) {
          end = k;
          break;
        }
      }
    }
    if (end < 0) continue;
    const body = masked.slice(j, end + 1);
    if (/\brtb\b/.test(body) || /\bisRtbAuth\b/.test(body)) continue;
    if (!/\bsupabase\b/.test(body) && !/\binvokeFunction\b/.test(body)) continue;
    for (let k = j; k <= end; k++) modes[k] = 1;
  }
}

function indexOfLine(src: string, line: number): number {
  if (line <= 1) return 0;
  let cur = 1;
  for (let i = 0; i < src.length; i++) {
    if (src[i] === "\n") {
      cur++;
      if (cur === line) return i + 1;
    }
  }
  return src.length;
}

function isAllowlisted(hit: ScanHit): RtbSupabaseAllowEntry | undefined {
  return RTB_SUPABASE_ACTION_ALLOWLIST.find((e) => {
    if (e.file !== hit.file) return false;
    if (e.kind !== hit.kind) return false;
    if (e.name !== hit.name) return false; // no "*" wildcards
    if (e.line !== 0 && e.line !== hit.line) return false;
    return true;
  });
}

export function classifyHit(hit: ScanHit, _src: string, modes: Uint8Array): ClassifiedHit {
  if (SUPABASE_ONLY_FILES.has(hit.file)) {
    return { ...hit, ok: true, via: "supabase-only-file" };
  }
  const idx = Math.min(Math.max(0, hit.index), modes.length - 1);
  const mode = modes[idx] ?? 0;
  if (mode === 1) {
    return { ...hit, ok: true, via: "supabase-region" };
  }
  const allow = isAllowlisted(hit);
  if (allow) {
    return { ...hit, ok: true, via: "allowlist", detail: allow.reason };
  }
  return {
    ...hit,
    ok: false,
    via: "leak",
    detail: "reachable under rtb and not on ACTION allowlist",
  };
}

/**
 * I/O exports in a supabase-only helper.
 * - Every `export async function` (may call local helpers that hit supabase).
 * - Sync `export function` whose body mentions supabase / invokeFunction.
 * Pure sync helpers (e.g. pairCombosWithResults) are excluded.
 */
export function listIoExportsInSupabaseOnlyFile(src: string): string[] {
  const normalized = normalizeEol(src);
  const masked = maskCommentsAndStrings(normalized);
  const names: string[] = [];
  const re = /export\s+(async\s+)?function\s+([A-Za-z_][\w]*)/g;
  let m: RegExpExecArray | null;
  while ((m = re.exec(masked)) !== null) {
    const isAsync = !!m[1];
    const name = m[2];
    if (!name) continue;
    if (isAsync) {
      names.push(name);
      continue;
    }
    const after = masked.slice(m.index);
    const bodyOpenRel = after.search(/\)\s*(?::\s*[^{=;]+)?\s*\{/);
    if (bodyOpenRel < 0) continue;
    const j = m.index + bodyOpenRel + after.slice(bodyOpenRel).indexOf("{");
    let d = 0;
    let end = -1;
    for (let k = j; k < masked.length; k++) {
      if (masked[k] === "{") d++;
      else if (masked[k] === "}") {
        d--;
        if (d === 0) {
          end = k;
          break;
        }
      }
    }
    if (end < 0) continue;
    const body = masked.slice(j, end + 1);
    if (/\bsupabase\b/.test(body) || /\binvokeFunction\b/.test(body)) {
      names.push(name);
    }
  }
  return names;
}

export type CrossHelperHit = {
  file: string;
  line: number;
  index: number;
  exportName: string;
  fromModule: string;
  snippet: string;
  ok: boolean;
  via: "supabase-region" | "leak";
  detail?: string;
};

/** True when call sits on the `: await name(` arm of a `rtb ? … : …` ternary. */
function isRtbTernaryFalseArm(src: string, callIndex: number, _exportName: string): boolean {
  const before = src.slice(Math.max(0, callIndex - 600), callIndex);
  const compact = before.replace(/\s+/g, " ").trimEnd();
  // Ends with `: await` (or `:`) immediately before the export name at callIndex.
  return (
    (/\brtb\s*\?/.test(compact) || /\bisRtbAuth\s*\(\s*\)\s*\?/.test(compact)) &&
    /:\s*(?:await)?$/.test(compact)
  );
}

/** Call sites of supabase-only I/O exports outside supabase-only regions. */
export function findSupabaseOnlyIoCallLeaks(
  fileRel: string,
  orig: string,
  ioExportNames: ReadonlySet<string>,
  exportToModule: ReadonlyMap<string, string>,
): CrossHelperHit[] {
  if (SUPABASE_ONLY_FILES.has(fileRel)) return [];
  // Unit tests may call helpers directly — not a production rtb leak.
  if (/\.(test|spec)\.(ts|tsx)$/.test(fileRel)) return [];
  const src = normalizeEol(orig);
  const masked = maskCommentsAndStrings(src);
  const modes = buildModeMap(masked);
  const out: CrossHelperHit[] = [];
  for (const name of ioExportNames) {
    const re = new RegExp(`\\b${name}\\s*\\(`, "g");
    let m: RegExpExecArray | null;
    while ((m = re.exec(masked)) !== null) {
      const idx = m.index;
      const mode = modes[Math.min(idx, modes.length - 1)] ?? 0;
      const snippet = src.split("\n")[lineOfIndex(src, idx) - 1]?.trim().slice(0, 120) || "";
      // mode 1 = supabase-only region (!rtb / else / enabled:!rtb). Ternary false arms too.
      if (mode === 1 || isRtbTernaryFalseArm(src, idx, name)) {
        out.push({
          file: fileRel,
          line: lineOfIndex(src, idx),
          index: idx,
          exportName: name,
          fromModule: exportToModule.get(name) || "?",
          snippet,
          ok: true,
          via: "supabase-region",
        });
        continue;
      }
      out.push({
        file: fileRel,
        line: lineOfIndex(src, idx),
        index: idx,
        exportName: name,
        fromModule: exportToModule.get(name) || "?",
        snippet,
        ok: false,
        via: "leak",
        detail: `rtb-reachable call to supabase-only I/O ${exportToModule.get(name)}::${name}`,
      });
    }
  }
  return out;
}

export function collectSupabaseOnlyIoExports(
  repoRoot: string,
): { names: Set<string>; exportToModule: Map<string, string> } {
  const names = new Set<string>();
  const exportToModule = new Map<string, string>();
  for (const rel of SUPABASE_ONLY_HELPER_FILES) {
    const abs = join(repoRoot, rel);
    let src: string;
    try {
      src = readFileSync(abs, "utf8");
    } catch {
      continue;
    }
    for (const n of listIoExportsInSupabaseOnlyFile(src)) {
      names.add(n);
      exportToModule.set(n, rel);
    }
  }
  return { names, exportToModule };
}

export function scanSrcTree(srcRoot: string, repoRoot: string): ClassifiedHit[] {
  const files = walkTsFiles(srcRoot);
  const out: ClassifiedHit[] = [];
  const { names: ioNames, exportToModule } = collectSupabaseOnlyIoExports(repoRoot);
  for (const abs of files) {
    const rel = relative(repoRoot, abs).replace(/\\/g, "/");
    // skip the scanner / allowlist themselves to avoid self-hits on examples in comments (masked anyway)
    if (rel.endsWith("rtbSupabaseStaticScan.ts")) continue;
    if (rel.endsWith("rtbSupabaseAllowlist.ts")) continue;
    const src = normalizeEol(readFileSync(abs, "utf8"));
    const masked = maskCommentsAndStrings(src);
    const modes = buildModeMap(masked);
    for (const hit of findHits(rel, src)) {
      out.push(classifyHit(hit, src, modes));
    }
    for (const cross of findSupabaseOnlyIoCallLeaks(rel, src, ioNames, exportToModule)) {
      if (!cross.ok) {
        out.push({
          file: cross.file,
          line: cross.line,
          index: cross.index,
          kind: "from",
          name: cross.exportName,
          snippet: cross.snippet,
          ok: false,
          via: "leak",
          detail: cross.detail,
        });
      }
    }
  }
  return out;
}

export function formatLeaks(leaks: ClassifiedHit[]): string {
  return leaks
    .map((h) => `${h.file}:${h.line} ${h.kind}(${h.name}) — ${h.detail || h.snippet}`)
    .join("\n");
}

/**
 * Regression: the original 10d bug was ScenarioDetail rtb/shared path calling
 * fetchCanonicalScript (supabase-only I/O). This fixture must be flagged.
 */
export function wouldFlagFetchCanonicalScriptInSharedPath(): boolean {
  const fixture = `
import { fetchCanonicalScript } from "@/lib/canonicalScript";
export async function runMode(rtb: boolean, id: string) {
  if (rtb) {
    await doRtb();
    return;
  }
}
export async function runSingleCombo(id: string) {
  const freshQ = await fetchCanonicalScript(id, "playwright_code");
  return freshQ;
}
`;
  const ioNames = new Set(["fetchCanonicalScript"]);
  const exportToModule = new Map([["fetchCanonicalScript", "src/lib/canonicalScript.ts"]]);
  const leaks = findSupabaseOnlyIoCallLeaks(
    "src/pages/ScenarioDetail.tsx",
    fixture,
    ioNames,
    exportToModule,
  ).filter((h) => !h.ok);
  return leaks.some((h) => h.exportName === "fetchCanonicalScript");
}

/** Modules whose mere import gives a path to Supabase / edge functions. */
export const SUPABASE_GATEWAY_MODULES = [
  "@/integrations/supabase/client",
  "@/lib/functions",
] as const;

export type ReachableSupabaseHit = {
  /** Import chain from the entry file to the offending file. */
  chain: string[];
  file: string;
  line: number;
  reason: string;
};

function resolveLocalImport(fromAbs: string, spec: string, repoRoot: string): string | null {
  let base: string;
  if (spec.startsWith("@/")) base = join(repoRoot, "src", spec.slice(2));
  else if (spec.startsWith("./") || spec.startsWith("../")) base = join(fromAbs, "..", spec);
  else return null; // package import (react, sonner, …) — not app code
  for (const cand of [base, `${base}.ts`, `${base}.tsx`, join(base, "index.ts"), join(base, "index.tsx")]) {
    try {
      if (statSync(cand).isFile()) return cand;
    } catch {
      /* try next */
    }
  }
  return null;
}

/**
 * #9d: prove an rtb-only module has NO path (direct or via helpers) to Supabase.
 * Walks the transitive local import graph from `entryRel` (type-only imports included,
 * conservatively) and reports any file that (a) imports a SUPABASE_GATEWAY_MODULES
 * entry or `supabase/functions/**`, or (b) contains a supabase.* / invokeFunction( call.
 */
export function findSupabaseReachableImports(entryRel: string, repoRoot: string): ReachableSupabaseHit[] {
  const hits: ReachableSupabaseHit[] = [];
  const seen = new Set<string>();
  const queue: { abs: string; chain: string[] }[] = [
    { abs: join(repoRoot, entryRel), chain: [entryRel] },
  ];
  const importRe = /\b(?:import|export)\s[^;]*?\bfrom\s*["']([^"']+)["']|\bimport\s*\(\s*["']([^"']+)["']\s*\)/g;
  while (queue.length) {
    const { abs, chain } = queue.shift()!;
    const rel = relative(repoRoot, abs).replace(/\\/g, "/");
    if (seen.has(rel)) continue;
    seen.add(rel);
    const src = normalizeEol(readFileSync(abs, "utf8"));
    for (const h of findHits(rel, src)) {
      hits.push({ chain, file: rel, line: h.line, reason: `${h.kind}:${h.name}` });
    }
    let m: RegExpExecArray | null;
    importRe.lastIndex = 0;
    while ((m = importRe.exec(src)) !== null) {
      const spec = m[1] || m[2];
      const line = src.slice(0, m.index).split("\n").length;
      if (
        (SUPABASE_GATEWAY_MODULES as readonly string[]).includes(spec) ||
        /(^|\/)supabase\/functions\//.test(spec) ||
        /integrations\/supabase/.test(spec)
      ) {
        hits.push({ chain, file: rel, line, reason: `imports ${spec}` });
        continue;
      }
      const next = resolveLocalImport(abs, spec, repoRoot);
      if (next) {
        const nextRel = relative(repoRoot, next).replace(/\\/g, "/");
        if (!seen.has(nextRel)) queue.push({ abs: next, chain: [...chain, nextRel] });
      }
    }
  }
  return hits;
}
