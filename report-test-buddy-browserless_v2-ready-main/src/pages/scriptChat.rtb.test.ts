import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { describe, expect, it } from "vitest";

const root = resolve(__dirname, "..");

describe("script agent chat rtb ungate (#7)", () => {
  it("ScenarioDetail ungates only Agent chat button", () => {
    const page = readFileSync(resolve(root, "pages/ScenarioDetail.tsx"), "utf8");
    expect(page).toContain('disabled={!script?.id || !code.trim()}');
    expect(page).toContain("Agent chat");
    // Other ACTIONS stay gated
    // AI_TEST_CHANGE_ACK: #9d ungated Generate (main) — was `disabled={rtb || genScript.isPending}`.
    expect(page).toContain("disabled={genScript.isPending}");
    expect(page).not.toContain("disabled={rtb || genScript.isPending}");
    expect(page).toContain("disabled={rtb || autoHealing || !!running}");
  });

  it("ScriptAgentChat uses X-RTB-Request + credentials include on rtb", () => {
    const chat = readFileSync(resolve(root, "components/ScriptAgentChat.tsx"), "utf8");
    expect(chat).toContain("X-RTB-Request");
    expect(chat).toContain('credentials: rtb ? "include"');
    expect(chat).toContain('"X-RTB-Request": "1"');
    expect(chat).toContain("scriptAgentChatUrl");
    expect(chat).toContain("fetchScriptAgentChat");
  });

  it("Vite /api proxy timeout is 900s", () => {
    const vite = readFileSync(resolve(root, "../vite.config.ts"), "utf8");
    expect(vite).toContain('"/api"');
    expect(vite).toMatch(/timeout:\s*900_000/);
    expect(vite).toMatch(/proxyTimeout:\s*900_000/);
  });

  it("API client exposes agent-chat path", () => {
    const api = readFileSync(resolve(root, "api/scriptChat.ts"), "utf8");
    expect(api).toContain("/api/v1/scripts/${scriptId}/agent-chat");
  });
});
