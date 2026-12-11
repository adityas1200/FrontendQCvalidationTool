/**
 * MANUAL spike companion (Y1/Z3 Option B) — NOT CI.
 * Reads the same local scripts as the Python spike:
 *   backend_py/.data/spike-input/*.js  (gitignored; you export them)
 *
 * Does NOT load the MSTR password from env/files. For login-bearing scripts,
 * set SPIKE_USERNAME + SPIKE_LOGIN_URL and type the password at the prompt
 * (stdin; not echoed to output files).
 *
 * Windows:
 *   $env:BROWSERLESS_TOKEN = Read-Host "BROWSERLESS_TOKEN"
 *   $env:BROWSERLESS_HOST = "http://127.0.0.1:3000"
 *   $env:NO_PROXY = "localhost,127.0.0.1"
 *   npm install playwright-core --no-save
 *   node scripts/spike_browserless_cdp.mjs
 */
import { writeFileSync, mkdirSync, readdirSync, readFileSync, existsSync } from "node:fs";
import { resolve, dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { createInterface } from "node:readline";
import { chromium } from "playwright-core";

const __dirname = dirname(fileURLToPath(import.meta.url));
const root = resolve(__dirname, "..");
const inputDir = resolve(root, "backend_py/.data/spike-input");
const outDir = resolve(root, "backend_py/.data/spike-browserless");
const shotsDir = join(outDir, "screenshots");
mkdirSync(outDir, { recursive: true });
mkdirSync(shotsDir, { recursive: true });

const host = (process.env.BROWSERLESS_HOST || "http://127.0.0.1:3000").replace(/\/$/, "");
const token = (process.env.BROWSERLESS_TOKEN || "").trim();
if (!token) {
  console.error("Set BROWSERLESS_TOKEN via Read-Host");
  process.exit(2);
}

function loadScripts() {
  if (!existsSync(inputDir)) {
    console.error(`Missing ${inputDir} — export 2–3 .js scripts there first`);
    process.exit(2);
  }
  const files = readdirSync(inputDir)
    .filter((f) => f.endsWith(".js"))
    .sort()
    .slice(0, 3);
  if (files.length < 2) {
    console.error(`Need 2–3 .js files in ${inputDir}, found ${files.length}`);
    process.exit(2);
  }
  return files.map((name) => ({
    name,
    code: readFileSync(join(inputDir, name), "utf8"),
  }));
}

async function promptPassword() {
  const rl = createInterface({ input: process.stdin, output: process.stderr });
  return new Promise((resolvePw) => {
    rl.question("MSTR password (not echoed to result files): ", (answer) => {
      rl.close();
      resolvePw(answer || "");
    });
  });
}

const samples = loadScripts();
const loginUrl = (process.env.SPIKE_LOGIN_URL || "").trim();
const username = (process.env.SPIKE_USERNAME || "").trim();
let password = "";
if (loginUrl || username) {
  password = await promptPassword();
}

const ws =
  host.replace(/^http/, "ws") +
  `?token=${encodeURIComponent(token)}`;
const browser = await chromium.connectOverCDP(ws);
try {
  for (const s of samples) {
    const context = await browser.newContext();
    const page = await context.newPage();
    // Scripts are full export-default Browserless functions — not eval'd here.
    // CDP spike only navigates + captures a smoke signal when script is opaque.
    // For parity, we run a minimal page check; full CDP execution of wrapped
    // export-default belongs in the runtime worker (10b). This file proves WS CDP.
    if (loginUrl) {
      await page.goto(loginUrl, { waitUntil: "domcontentloaded", timeout: 60_000 });
      if (username) {
        // Best-effort fill; real selectors live inside exported scripts (/function path).
        const userSel = 'input[type="text"], input[name*="user" i], input[id*="user" i]';
        const passSel = 'input[type="password"]';
        if (await page.locator(userSel).first().count()) {
          await page.locator(userSel).first().fill(username);
        }
        if (password && (await page.locator(passSel).first().count())) {
          await page.locator(passSel).first().fill(password);
        }
      }
    } else {
      await page.goto("about:blank");
    }
    const title = await page.title().catch(() => "");
    const shotPath = join(shotsDir, `${s.name}.cdp.png`);
    await page.screenshot({ path: shotPath, fullPage: false }).catch(() => {});
    const safe = {
      ok: true,
      name: s.name,
      title,
      code_bytes: Buffer.byteLength(s.code, "utf8"),
      note: "CDP smoke + optional login URL; full script body runs via /function spike",
    };
    const dump = JSON.stringify(safe, null, 2);
    if (password && dump.includes(password)) {
      throw new Error("spike_output_contains_password");
    }
    writeFileSync(resolve(outDir, `${s.name}.cdp.json`), dump);
    console.log(`OK cdp ${s.name} title=${title ? "[set]" : "[empty]"}`);
    await context.close();
  }
} finally {
  await browser.close();
  password = "";
}
console.log("Wrote", outDir);
