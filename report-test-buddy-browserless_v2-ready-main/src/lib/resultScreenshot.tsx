import { isRtbAuth } from "@/lib/authMode";

type ScreenshotResult = {
  id?: string | null;
  has_screenshot?: boolean;
  screenshot_available?: boolean;
  screenshot_url?: string | null;
  screenshot_status?: "available" | "screenshot_expired" | null;
};

function isUnsafeScreenshotUrl(url: string): boolean {
  const low = url.toLowerCase();
  return (
    low.includes("supabase.co") ||
    low.includes("/storage/v1/") ||
    /[?&](token|signature|x-amz-signature)=/i.test(url) ||
    /x-amz-/i.test(url)
  );
}

/** RTB-safe screenshot link; never renders supabase.co or signed URLs. */
export function ResultScreenshotLink({
  result,
  className = "text-accent hover:underline",
}: {
  result?: ScreenshotResult | null;
  className?: string;
}) {
  if (!result) return null;
  const url = result.screenshot_url;
  if (url && isUnsafeScreenshotUrl(url)) {
    return (
      <span className="text-muted-foreground text-xs">Screenshot not available yet</span>
    );
  }
  // RTB returns flags only for a private S3 object; turn the result id (never the
  // storage key) into the existing authenticated stream endpoint. Presentation remains
  // the same Deno case-card link, with no eager image fetch.
  const rtbStreamUrl = isRtbAuth() && result.screenshot_available && result.id
    ? `/api/v1/test-results/${encodeURIComponent(result.id)}/screenshot`
    : null;
  if ((result.screenshot_available && url) || rtbStreamUrl) {
    return (
      <a href={rtbStreamUrl || url!} target="_blank" rel="noreferrer" className={className}>
        View screenshot →
      </a>
    );
  }
  // Explicit RTB/stream expiry status only — do not change Supabase-mode copy.
  if (result.screenshot_status === "screenshot_expired") {
    return (
      <span className="text-muted-foreground text-xs">Screenshot expired</span>
    );
  }
  if (result.has_screenshot && !result.screenshot_available) {
    return (
      <span className="text-muted-foreground text-xs">Screenshot not available yet</span>
    );
  }
  if (url) {
    return (
      <a href={url} target="_blank" rel="noreferrer" className={className}>
        View screenshot →
      </a>
    );
  }
  return null;
}
