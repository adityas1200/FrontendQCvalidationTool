/**
 * RTB (Python + RDS) migration status for UI chrome.
 * Only paths listed as migrated render real screens under VITE_AUTH_MODE=rtb.
 */

export type RtbNavItem = {
  to: string;
  label: string;
  /** Match NavLink `end` for `/` */
  end?: boolean;
  adminOnly?: boolean;
  migrated: boolean;
};

/** Sidebar order matches the classic AppLayout. */
export const RTB_NAV_ITEMS: RtbNavItem[] = [
  { to: "/", label: "Dashboard", end: true, migrated: true },
  { to: "/reports", label: "Screens", migrated: true },
  { to: "/scenarios", label: "Tests execution status", migrated: true },
  { to: "/runs", label: "Runs", migrated: true },
  { to: "/sql-templates", label: "SQL templates", migrated: true },
  { to: "/profile", label: "Profile", migrated: true },
  { to: "/admin/users", label: "Users", adminOnly: true, migrated: true },
  { to: "/settings", label: "Settings", adminOnly: true, migrated: true },
];

const MIGRATED = new Set(
  RTB_NAV_ITEMS.filter((i) => i.migrated).map((i) => i.to),
);

/**
 * Retired RTB routes that redirect elsewhere (do not migrate the old page).
 * `/checks` → ChecksRedirect; delete `Checks.tsx` at Supabase removal.
 */
export const RTB_RETIRED_REDIRECTS: ReadonlyArray<{
  path: string;
  note: string;
}> = [
  {
    path: "/checks",
    note: "retired → redirect (delete Checks.tsx at Supabase removal)",
  },
];

/** True if this path is a migrated RTB screen (prefix-aware for detail routes). */
export function isRtbMigratedPath(pathname: string): boolean {
  const path = pathname.split("?")[0].replace(/\/$/, "") || "/";
  if (MIGRATED.has(path)) return true;
  if (path.startsWith("/sql-templates")) return true;
  if (path.startsWith("/reports")) return true;
  if (path === "/tests") return true;
  if (path.startsWith("/scenarios/")) return true; // 7a shell + meta
  if (path.startsWith("/runs/")) return true;
  if (path.startsWith("/settings")) return true;
  // Retired redirects are "handled" (not NotMigrated placeholders).
  if (path === "/checks" || path.startsWith("/checks/")) return true;
  return false;
}

export function rtbPlaceholderTitle(pathname: string): string {
  const path = pathname.split("?")[0];
  if (path === "/" || path === "") return "Dashboard";
  if (path.startsWith("/reports")) return "Screens";
  if (path.startsWith("/scenarios") || path === "/tests") return "Tests execution status";
  if (path.startsWith("/runs")) return "Runs";
  // retired → redirect (delete Checks.tsx at Supabase removal)
  if (path.startsWith("/checks")) return "Checks (retired → redirect)";
  if (path.startsWith("/admin/users")) return "Users";
  if (path.startsWith("/settings")) return "Settings";
  return "This page";
}
