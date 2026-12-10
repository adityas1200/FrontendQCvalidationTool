import { NavLink as RRNavLink } from "react-router-dom";
import { ReactNode } from "react";
import { cn } from "@/lib/utils";
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from "@/components/ui/tooltip";

export const NavLink = ({
  to,
  children,
  icon,
  end,
  pendingMigration,
}: {
  to: string;
  children: ReactNode;
  icon?: ReactNode;
  end?: boolean;
  /** When true, show a small dot + tooltip instead of a truncating text badge. */
  pendingMigration?: boolean;
}) => (
  <RRNavLink
    to={to}
    end={end ?? to === "/"}
    className={({ isActive }) =>
      cn(
        "flex items-center gap-2 rounded-md px-3 py-2 text-sm transition-colors",
        isActive ? "bg-secondary text-foreground" : "text-muted-foreground hover:bg-secondary/50 hover:text-foreground",
      )
    }
  >
    {icon}
    <span className="flex min-w-0 flex-1 items-center gap-2">
      <span className="min-w-0 truncate font-semibold">{children}</span>
      {pendingMigration ? (
        <TooltipProvider delayDuration={200}>
          <Tooltip>
            <TooltipTrigger asChild>
              <span
                className="inline-block h-2 w-2 shrink-0 rounded-full bg-amber-500/90 ring-1 ring-amber-600/40"
                aria-label="Not migrated yet"
              />
            </TooltipTrigger>
            <TooltipContent side="right" className="text-xs">
              Not migrated yet
            </TooltipContent>
          </Tooltip>
        </TooltipProvider>
      ) : null}
    </span>
  </RRNavLink>
);
