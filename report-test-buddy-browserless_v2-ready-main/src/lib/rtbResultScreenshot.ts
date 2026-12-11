/** Fetch PNG bytes for a test_result via streaming endpoint (K5/K6 / 10d). */
export async function fetchResultScreenshotObjectUrl(
  testResultId: string,
): Promise<{ url: string | null; expired: boolean }> {
  try {
    const res = await fetch(`/api/v1/test-results/${testResultId}/screenshot`, {
      credentials: "include",
      headers: { "X-RTB-Request": "1" },
    });
    if (res.status === 404) {
      let code = "screenshot_expired";
      try {
        const body = await res.json();
        code = body?.error || code;
      } catch {
        /* ignore */
      }
      return { url: null, expired: code === "screenshot_expired" || true };
    }
    if (!res.ok) return { url: null, expired: true };
    const blob = await res.blob();
    return { url: URL.createObjectURL(blob), expired: false };
  } catch {
    return { url: null, expired: true };
  }
}
