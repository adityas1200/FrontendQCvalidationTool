import { readFileSync } from "node:fs";
import { resolve } from "node:path";

describe("profile + users rtb wiring", () => {
  it("Profile uses /api/v1 auth change-password and has no static supabase import", () => {
    const src = readFileSync(resolve(process.cwd(), "src/pages/Profile.tsx"), "utf8");
    expect(src).toContain('from "@/api/auth"');
    expect(src).toContain("changePassword");
    expect(src).not.toMatch(/import\s+\{\s*supabase\s*\}\s+from/);
    expect(src).not.toContain("supabase.co");
  });

  it("AdminUsers uses /api/v1 users helpers and lazy-loads edge invoke only for non-rtb", () => {
    const src = readFileSync(resolve(process.cwd(), "src/pages/AdminUsers.tsx"), "utf8");
    expect(src).toContain('from "@/api/users"');
    expect(src).toContain("usersApi.listUsers");
    expect(src).toContain('await import("@/lib/functions")');
    expect(src).not.toMatch(/import\s+\{\s*invokeFunction\s*\}\s+from/);
    expect(src).not.toContain("supabase.co");
  });

  it("Auth hides bootstrap in rtb mode", () => {
    const src = readFileSync(resolve(process.cwd(), "src/pages/Auth.tsx"), "utf8");
    expect(src).toContain("showBootstrap = needsBootstrap && !rtb");
    expect(src).toMatch(/if\s*\(\s*rtb\s*\)\s*\{[\s\S]*setCheckingBootstrap\(false\)/);
  });
});
