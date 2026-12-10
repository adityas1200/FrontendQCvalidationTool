import { isRtbAuth } from "@/lib/authMode";

const SUPABASE_HOST = /\.supabase\.co$/i;

/**
 * In VITE_AUTH_MODE=rtb, fail closed on any request to *.supabase.co.
 * Call once at app boot.
 */
export function installRtbSupabaseGuard(): void {
  if (!isRtbAuth() || typeof window === "undefined") return;

  const originalFetch = window.fetch.bind(window);
  window.fetch = (input: RequestInfo | URL, init?: RequestInit) => {
    const url =
      typeof input === "string"
        ? input
        : input instanceof URL
          ? input.href
          : input.url;
    try {
      const host = new URL(url, window.location.origin).hostname;
      if (SUPABASE_HOST.test(host)) {
        return Promise.reject(
          new Error(`rtb mode: blocked request to Supabase host ${host}`),
        );
      }
    } catch {
      /* relative / opaque — allow */
    }
    return originalFetch(input, init);
  };
}
