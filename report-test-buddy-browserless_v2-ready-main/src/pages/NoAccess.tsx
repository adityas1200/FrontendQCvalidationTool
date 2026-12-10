import { AppLayout } from "@/components/AppLayout";

export default function NoAccess() {
  return (
    <AppLayout>
      <div className="p-8 max-w-lg mx-auto text-center space-y-2">
        <h1 className="text-2xl font-semibold">No access</h1>
        <p className="text-sm text-muted-foreground">
          You do not have permission to view this page. Contact an administrator if you need access.
        </p>
      </div>
    </AppLayout>
  );
}