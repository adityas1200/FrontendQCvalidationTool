import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { describe, expect, it } from "vitest";

describe("settings rtb wiring", () => {
  it("Settings page uses /api/v1/settings for all tabs; warehouse Test uses Python API in rtb", () => {
    const page = readFileSync(resolve(__dirname, "../pages/Settings.tsx"), "utf8");
    expect(page).toContain('from "@/api/settings"');
    expect(page).toContain("listLlmProviders");
    expect(page).toContain("listWarehouses");
    expect(page).toContain("listCredentials");
    expect(page).toContain("listApiTokens"); // ApiTab (supabase-mode); tab hidden in rtb
    expect(page).toMatch(/!rtb && <TabsTrigger value="api">External Triggers<\/TabsTrigger>/);
    expect(page).toContain("AGENTS_RTB");
    expect(page).toContain("createWorkstream");
    expect(page).toContain("has_api_key_secret");
    expect(page).toContain("has_ws_secret");
    expect(page).toContain("has_password_secret");
    expect(page).toContain("Leave blank to keep existing password");
    expect(page).toContain("testWarehouseConnectivityApi");
    expect(page).toContain("previewDeleteWarehouse");
    expect(page).toContain("lose their warehouse");
    expect(page).toContain("lose their credential");
    // #12a R6: rtb "nothing fires" banner removed (scheduler shipped)
    expect(page).not.toContain("scheduler is not migrated");
    expect(page).not.toContain("nothing fires");
  });

  it("settings API client covers 6a+6b paths", () => {
    const src = readFileSync(resolve(__dirname, "./settings.ts"), "utf8");
    expect(src).toContain('/api/v1/settings/llm-providers');
    expect(src).toContain('/api/v1/settings/agent-models');
    expect(src).toContain('/api/v1/settings/browser-runtimes');
    expect(src).toContain('/api/v1/settings/schedules');
    expect(src).toContain("/api/v1/settings/warehouse-connectors");
    expect(src).toContain("/api/v1/settings/warehouse-connectors/test");
    expect(src).toContain("/api/v1/settings/credential-profiles");
    expect(src).toContain("/api/v1/settings/api-tokens");
  });
});
