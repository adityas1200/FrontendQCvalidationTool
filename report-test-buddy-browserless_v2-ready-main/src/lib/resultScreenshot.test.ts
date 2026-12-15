import { afterEach, describe, expect, it, vi } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import { ResultScreenshotLink } from "./resultScreenshot";

afterEach(() => {
  vi.unstubAllEnvs();
});

describe("ResultScreenshotLink", () => {
  it("shows unavailable copy when API flags has_screenshot without a safe URL (Supabase-mode)", () => {
    const html = renderToStaticMarkup(
      ResultScreenshotLink({
        result: {
          has_screenshot: true,
          screenshot_available: false,
          screenshot_url: null,
        },
      }),
    );
    expect(html).toContain("Screenshot not available yet");
    expect(html).not.toContain("href=");
    expect(html).not.toContain("supabase.co");
  });

  it("shows expired copy only when screenshot_status is screenshot_expired", () => {
    const html = renderToStaticMarkup(
      ResultScreenshotLink({
        result: {
          has_screenshot: true,
          screenshot_available: false,
          screenshot_url: null,
          screenshot_status: "screenshot_expired",
        },
      }),
    );
    expect(html).toContain("Screenshot expired");
  });

  it("never renders a supabase.co or signed URL even if marked available", () => {
    const html = renderToStaticMarkup(
      ResultScreenshotLink({
        result: {
          has_screenshot: true,
          screenshot_available: true,
          screenshot_url: "https://xyz.supabase.co/storage/v1/object/sign/x?token=abc",
        },
      }),
    );
    expect(html).toContain("Screenshot not available yet");
    expect(html).not.toContain("href=");
    expect(html).not.toContain("supabase.co");
  });

  it("links local /screenshot paths when available", () => {
    const html = renderToStaticMarkup(
      ResultScreenshotLink({
        result: {
          has_screenshot: true,
          screenshot_available: true,
          screenshot_url: "/screenshot/local-demo.png",
        },
      }),
    );
    expect(html).toContain('href="/screenshot/local-demo.png"');
    expect(html).toContain("View screenshot");
  });

  it("uses the authenticated RTB screenshot stream when the API intentionally withholds the S3 key", () => {
    vi.stubEnv("VITE_AUTH_MODE", "rtb");
    const resultId = "11111111-2222-3333-4444-555555555555";
    const html = renderToStaticMarkup(
      ResultScreenshotLink({
        result: {
          id: resultId,
          has_screenshot: true,
          screenshot_available: true,
          screenshot_url: null,
          screenshot_status: "available",
        },
      }),
    );
    expect(html).toContain(`href="/api/v1/test-results/${resultId}/screenshot"`);
    expect(html).toContain("View screenshot");
    expect(html).not.toContain("runs/");
    expect(html).not.toContain("x-amz-");
  });
});
