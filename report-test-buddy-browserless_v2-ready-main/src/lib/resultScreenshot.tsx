type ScreenshotResult = {
  has_screenshot?: boolean;
  screenshot_available?: boolean;
  screenshot_url?: string | null;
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
  if (result.screenshot_available && url) {
    return (
      <a href={url} target="_blank" rel="noreferrer" className={className}>
        View screenshot →
      </a>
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
