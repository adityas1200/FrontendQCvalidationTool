import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { describe, expect, it } from "vitest";

describe("ProtectedRoute admin gate", () => {
  it("renders NoAccess instead of redirect for non-admin", () => {
    const src = readFileSync(resolve(process.cwd(), "src/components/ProtectedRoute.tsx"), "utf8");
    expect(src).toContain('import NoAccess from "@/pages/NoAccess"');
    expect(src).toContain("adminOnly && !isAdmin");
    expect(src).toContain("<NoAccess />");
    expect(src).not.toContain('<Navigate to="/"');
  });

  it("NoAccess page shows heading", () => {
    const src = readFileSync(resolve(process.cwd(), "src/pages/NoAccess.tsx"), "utf8");
    expect(src).toContain("No access");
  });
});