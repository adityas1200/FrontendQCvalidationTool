/** Default remains supabase so existing behaviour is unchanged. */
export type AuthMode = "supabase" | "rtb";

export function getAuthMode(): AuthMode {
  const raw = String(import.meta.env.VITE_AUTH_MODE || "supabase").trim().toLowerCase();
  return raw === "rtb" ? "rtb" : "supabase";
}

export function isRtbAuth(): boolean {
  return getAuthMode() === "rtb";
}
