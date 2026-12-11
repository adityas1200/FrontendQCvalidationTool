import { checksRedirectTarget } from "./ChecksRedirect";
import { RTB_RETIRED_REDIRECTS, isRtbMigratedPath } from "@/lib/rtbMigration";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";

const UUID = "a1b2c3d4-e5f6-7890-abcd-ef1234567890";

describe("ChecksRedirect (rtb retired /checks)", () => {
  it("maps query params to migrated routes", () => {
    expect(checksRedirectTarget("")).toBe("/scenarios?status=fail");
    expect(checksRedirectTarget("?")).toBe("/scenarios?status=fail");
    expect(checksRedirectTarget(`?run_id=${UUID}`)).toBe(`/runs/${UUID}`);
    expect(checksRedirectTarget(`run_id=${UUID}`)).toBe(`/runs/${UUID}`);
    expect(checksRedirectTarget("?run_id=not-a-uuid")).toBe("/scenarios");
    expect(checksRedirectTarget("?run_id=")).toBe("/scenarios?status=fail");
    expect(checksRedirectTarget("?status=pass")).toBe("/scenarios?status=pass");
    expect(checksRedirectTarget("?status=")).toBe("/scenarios?status=fail");
    expect(checksRedirectTarget(`?workstream_id=${UUID}`)).toBe(
      `/scenarios?status=fail&workstream_id=${UUID}`,
    );
    expect(checksRedirectTarget(`?status=pass&workstream_id=${UUID}`)).toBe(
      `/scenarios?status=pass&workstream_id=${UUID}`,
    );
    // run_id wins over status / workstream
    expect(
      checksRedirectTarget(`?run_id=${UUID}&status=pass&workstream_id=${UUID}`),
    ).toBe(`/runs/${UUID}`);
  });

  it("is marked retired → redirect in rtbMigration", () => {
    expect(RTB_RETIRED_REDIRECTS).toEqual(
      expect.arrayContaining([
        expect.objectContaining({
          path: "/checks",
          note: expect.stringMatching(/retired → redirect/i),
        }),
      ]),
    );
    expect(isRtbMigratedPath("/checks")).toBe(true);
  });

  it("RtbRoutes mounts ChecksRedirect; SupabaseRoutes still mounts Checks", () => {
    const app = readFileSync(resolve(process.cwd(), "src/App.tsx"), "utf8");
    expect(app).toContain('import ChecksRedirect from "./pages/ChecksRedirect"');
    expect(app).toContain('import Checks from "./pages/Checks"');
    // Split on function bodies so we don't confuse the two route trees.
    const rtb = app.slice(app.indexOf("function RtbRoutes"), app.indexOf("function SupabaseRoutes"));
    const sb = app.slice(app.indexOf("function SupabaseRoutes"));
    expect(rtb).toContain('<ChecksRedirect />');
    expect(rtb).toContain('path="/checks"');
    expect(rtb).not.toMatch(/<Checks\s*\/>/);
    expect(sb).toContain('<Checks />');
    expect(sb).toContain('path="/checks"');
    expect(sb).not.toContain("ChecksRedirect");
  });
});
