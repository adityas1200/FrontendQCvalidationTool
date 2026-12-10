import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { describe, expect, it } from "vitest";

describe("Auth rtb guards", () => {
  it("does not invoke bootstrap-admin on the rtb login path", () => {
    const authSrc = readFileSync(resolve(process.cwd(), "src/pages/Auth.tsx"), "utf8");
    expect(authSrc).toContain("if (rtb)");
    const rtbLoginIdx = authSrc.indexOf("if (rtb) {");
    const bootstrapInvokeIdx = authSrc.indexOf('invokeFunction("bootstrap-admin"');
    expect(rtbLoginIdx).toBeGreaterThan(-1);
    expect(bootstrapInvokeIdx).toBeGreaterThan(-1);
    expect(authSrc.indexOf("return;", rtbLoginIdx)).toBeLessThan(bootstrapInvokeIdx);
    expect(authSrc).toContain("showBootstrap = needsBootstrap && !rtb");
  });
});