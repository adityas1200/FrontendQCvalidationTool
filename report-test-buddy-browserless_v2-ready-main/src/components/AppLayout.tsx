import { ReactNode } from "react";
import logo from "@/assets/logo.png";
import { NavLink } from "@/components/NavLink";
import { useAuth } from "@/contexts/AuthContext";
import { isRtbAuth } from "@/lib/authMode";
import { RTB_NAV_ITEMS } from "@/lib/rtbMigration";
import { Activity, FileText, Settings, Bug, FlaskConical, Database, Users, UserCircle, LogOut } from "lucide-react";
import { Button } from "@/components/ui/button";

const ICONS: Record<string, ReactNode> = {
  "/": <Activity className="h-4 w-4" />,
  "/reports": <FileText className="h-4 w-4" />,
  "/scenarios": <FlaskConical className="h-4 w-4" />,
  "/runs": <Bug className="h-4 w-4" />,
  "/sql-templates": <Database className="h-4 w-4" />,
  "/profile": <UserCircle className="h-4 w-4" />,
  "/admin/users": <Users className="h-4 w-4" />,
  "/settings": <Settings className="h-4 w-4" />,
};

export const AppLayout = ({ children }: { children: ReactNode }) => {
  const { user, isAdmin, signOut } = useAuth();
  const rtb = isRtbAuth();

  const primary = RTB_NAV_ITEMS.filter((i) => !i.adminOnly && i.to !== "/profile");
  const profile = RTB_NAV_ITEMS.find((i) => i.to === "/profile");
  const admin = RTB_NAV_ITEMS.filter((i) => i.adminOnly);

  return (
    <div className="h-screen overflow-hidden flex bg-background">
      <aside className="dark h-screen w-56 shrink-0 overflow-hidden border-r border-border bg-sidebar text-sidebar-foreground p-4 flex flex-col gap-1">
        <div className="px-3 py-4 flex items-center gap-2">
          <img src={logo} alt="Agentic Frontend Validations logo" width={32} height={32} className="h-8 w-8" />
          <div>
            <div className="text-sm font-semibold tracking-tight leading-tight">
              Agentic Frontend
              <br />
              Validations
            </div>
          </div>
        </div>

        {primary.map((item) => (
          <NavLink
            key={item.to}
            to={item.to}
            end={item.end}
            icon={ICONS[item.to]}
            pendingMigration={rtb && !item.migrated}
          >
            {item.label}
          </NavLink>
        ))}

        <div className="mt-auto shrink-0 space-y-1">
          {user && (
            <div className="px-3 py-2 text-xs text-muted-foreground truncate" title={user.email || ""}>
              {user.email}
            </div>
          )}
          {profile && (
            <NavLink
              to={profile.to}
              icon={ICONS[profile.to]}
              pendingMigration={rtb && !profile.migrated}
            >
              {profile.label}
            </NavLink>
          )}
          {isAdmin &&
            admin.map((item) => (
              <NavLink
                key={item.to}
                to={item.to}
                icon={ICONS[item.to]}
                pendingMigration={rtb && !item.migrated}
              >
                {item.label}
              </NavLink>
            ))}
          {user && (
            <Button
              onClick={signOut}
              variant="ghost"
              size="sm"
              className="w-full justify-start text-muted-foreground"
            >
              <LogOut className="h-4 w-4 mr-2" /> Sign out
            </Button>
          )}
        </div>
      </aside>
      <main className="min-h-0 min-w-0 flex-1 overflow-auto">{children}</main>
    </div>
  );
};
