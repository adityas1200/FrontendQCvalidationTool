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
  { to: "/settings", label: "Settings", adminOnly: true, migrated: false },
];

const MIGRATED = new Set(
  RTB_NAV_ITEMS.filter((i) => i.migrated).map((i) => i.to),
);

/** True if this path is a migrated RTB screen (prefix-aware for detail routes). */
const SCENARIO_DETAIL = /^\/scenarios\/[^/]+$/;

export function isRtbMigratedPath(pathname: string): boolean {
  const path = pathname.split("?")[0].replace(/\/$/, "") || "/";
  if (SCENARIO_DETAIL.test(path)) return false;
  if (MIGRATED.has(path)) return true;
  if (path.startsWith("/sql-templates")) return true;
  if (path.startsWith("/reports")) return true;
  if (path === "/tests") return true;
  if (path.startsWith("/runs/")) return true;
  return false;
}

export function rtbPlaceholderTitle(pathname: string): string {
  const path = pathname.split("?")[0];
  if (path === "/" || path === "") return "Dashboard";
  if (path.startsWith("/reports")) return "Screens";
  if (path.startsWith("/scenarios") || path === "/tests") return "Tests execution status";
  if (path.startsWith("/runs")) return "Runs";
  if (path.startsWith("/checks")) return "Checks";
  if (path.startsWith("/profile")) return "Profile";
  if (path.startsWith("/admin/users")) return "Users";
  if (path.startsWith("/settings")) return "Settings";
  return "This page";
}
