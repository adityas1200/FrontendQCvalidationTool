import { useLocation } from "react-router-dom";
import { AppLayout } from "@/components/AppLayout";
import { rtbPlaceholderTitle } from "@/lib/rtbMigration";

/**
 * Placeholder for routes not yet on Python/RDS.
 * Intentionally imports no Supabase client and performs no network DB calls.
 */
export default function NotMigrated() {
  const { pathname } = useLocation();
  const title = rtbPlaceholderTitle(pathname);

  return (
    <AppLayout>
      <div className="p-8 space-y-3">
        <div className="inline-flex items-center rounded border border-border bg-muted px-2 py-0.5 text-[11px] font-medium text-muted-foreground">
          Not migrated yet
        </div>
        <h1 className="text-2xl font-bold italic">{title}</h1>
        <p className="mt-2 max-w-xl text-sm text-muted-foreground">
          This screen still lives on Supabase in production mode. Under{" "}
          <code className="text-xs">VITE_AUTH_MODE=rtb</code> it is a placeholder only — no
          Supabase calls are made. SQL Templates is available today; other screens will move in
          batches per the migration map.
        </p>
      </div>
    </AppLayout>
  );
}
