import { describe, expect, it } from "vitest";
import { isRtbMigratedPath, rtbPlaceholderTitle, RTB_NAV_ITEMS } from "./rtbMigration";

describe("rtbMigration", () => {
  it("marks dashboard, screens, sql-templates, scenarios list, runs, profile, users, settings as migrated", () => {
    const migrated = RTB_NAV_ITEMS.filter((i) => i.migrated).map((i) => i.to);
    expect(migrated).toEqual([
      "/",
      "/reports",
      "/scenarios",
      "/runs",
      "/sql-templates",
      "/profile",
      "/admin/users",
      "/settings",
    ]);
  });

  it("isRtbMigratedPath", () => {
    expect(isRtbMigratedPath("/sql-templates")).toBe(true);
    expect(isRtbMigratedPath("/")).toBe(true);
    expect(isRtbMigratedPath("/reports")).toBe(true);
    expect(isRtbMigratedPath("/reports/abc")).toBe(true);
    expect(isRtbMigratedPath("/scenarios")).toBe(true);
    expect(isRtbMigratedPath("/tests")).toBe(true);
    expect(isRtbMigratedPath("/runs")).toBe(true);
    expect(isRtbMigratedPath("/runs/abc")).toBe(true);
    expect(isRtbMigratedPath("/profile")).toBe(true);
    expect(isRtbMigratedPath("/admin/users")).toBe(true);
    expect(isRtbMigratedPath("/settings")).toBe(true);
    expect(isRtbMigratedPath("/settings?tab=llm")).toBe(true);
    expect(isRtbMigratedPath("/scenarios/uuid-here")).toBe(true);
  });

  it("rtbPlaceholderTitle", () => {
    expect(rtbPlaceholderTitle("/")).toBe("Dashboard");
    expect(rtbPlaceholderTitle("/reports/x")).toBe("Screens");
    expect(rtbPlaceholderTitle("/settings")).toBe("Settings");
  });
});