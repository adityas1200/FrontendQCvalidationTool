import { useMemo, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { supabase } from "@/integrations/supabase/client";
import { isRtbAuth } from "@/lib/authMode";
import { cancelRun, deleteRun, fetchRun, fetchRunDeletePreview, fetchRunResults, fetchRunScopeScenarios } from "@/api/runs";
import { ApiError } from "@/api/client";
import { useParams, useNavigate, useSearchParams } from "react-router-dom";
import { AppLayout } from "@/components/AppLayout";
import { Card, CardContent } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { RunScenarioCard } from "@/components/RunScenarioCard";
import { StatusChip } from "@/components/StatusChip";
import { RunTimingCard } from "@/components/RunTimingCard";
import { countRunCases, deriveRunResults, presentedRunStatus } from "@/lib/runPresentation";
import { Button } from "@/components/ui/button";
import { Download, XCircle, Trash2 } from "lucide-react";
import { toast } from "@/hooks/use-toast";
import { fetchRunAssertionSpecs, fetchRunAssertionSpecsForRun, fetchRunTestResults } from "@/lib/runTestResults";
import { SCENARIO_SCRIPT_STALE_MS } from "@/lib/scenarioScriptQuery";
import { effectiveRunBounds } from "@/lib/runTiming";
import { runningScopePlaceholders } from "@/lib/runScopePlaceholders";
import { exportRunToExcel, isRunExportable } from "@/lib/exportRunExcel";

function formatRunDuration(startedAt?: string | null, finishedAt?: string | null) {
  if (!startedAt) return "—";
  const start = new Date(startedAt).getTime();
  const end = finishedAt ? new Date(finishedAt).getTime() : Date.now();
  if (!Number.isFinite(start) || !Number.isFinite(end)) return "—";
  const totalSeconds = Math.max(0, Math.floor((end - start) / 1000));
  const hours = Math.floor(totalSeconds / 3600);
  const minutes = Math.floor((totalSeconds % 3600) / 60);
  const seconds = totalSeconds % 60;
  return [
    hours ? `${hours}h` : "",
    minutes || hours ? `${minutes}m` : "",
    `${seconds}s`,
  ].filter(Boolean).join(" ");
}

function mapRtbResultRow(row: any) {
  return {
    ...row,
    scenarios: row.scenario_id
      ? {
          id: row.scenario_id,
          title: row.scenario_title,
          type: row.scenario_type,
          criticality: row.criticality,
          report_id: row.report_id,
          reports: row.report_id
            ? {
                id: row.report_id,
                name: row.report_name,
                workstream_id: row.workstream_id,
                workstreams: row.workstream_id
                  ? { id: row.workstream_id, name: row.workstream_name }
                  : null,
              }
            : null,
        }
      : null,
  };
}

export default function RunDetail() {
  const rtb = isRtbAuth();
  const { id } = useParams();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [search, setSearch] = useState("");
  const [status, setStatus] = useState("all");
  const [wsId, setWsId] = useState("all");
  const [searchParams] = useSearchParams();
  const [reportId, setReportId] = useState(searchParams.get("report") || "all");
  const [criticality, setCriticality] = useState("all");

  const { data: run } = useQuery({
    queryKey: ["run", id, rtb],
    queryFn: async () => {
      if (rtb && id) return fetchRun(id);
      return (await supabase.from("runs").select("*").eq("id", id!).maybeSingle()).data;
    },
    refetchInterval: (q) => ((q.state.data as any)?.status === "running" ? 3000 : false),
    staleTime: 0,
    refetchOnMount: "always",
  });
  const isRunning = run?.status === "running";
  const { data: results, refetch } = useQuery({
    queryKey: ["results", id, rtb],
    queryFn: async () => {
      if (rtb && id) {
        const res = await fetchRunResults(id, { include_payloads: true, limit: 2000 });
        return res.items
          .map(mapRtbResultRow)
          .sort(
            (a, b) =>
              String(a.created_at).localeCompare(String(b.created_at)) ||
              String(a.id).localeCompare(String(b.id)),
          );
      }
      return (await fetchRunTestResults(id ? [id] : []))
        .sort(
          (a, b) =>
            String(a.created_at).localeCompare(String(b.created_at)) ||
            String(a.id).localeCompare(String(b.id)),
        );
    },
    refetchInterval: isRunning ? 3000 : false,
    staleTime: 0,
    refetchOnMount: "always",
  });

  // Deno RunDetail showed client-only pending placeholders for every in-scope,
  // non-deferred scenario while a suite was running. RTB asks the Python API for
  // the same display-only metadata. A failed lookup deliberately falls back to
  // stored results; it must never break Run Detail or manufacture DB rows.
  const { data: scopeScenarios, isError: scopeScenariosFailed } = useQuery({
    queryKey: ["run-scope-scenarios", id, rtb, (run as any)?.scope_type, (run as any)?.scope_id],
    enabled: !!id && isRunning,
    queryFn: async () => {
      if (rtb) {
        const res = await fetchRunScopeScenarios(id!);
        return res.items.map((s) => ({
          id: s.id,
          title: s.title,
          type: s.type,
          criticality: s.criticality,
          report_id: s.report_id,
          reports: {
            id: s.report.id,
            name: s.report.name,
            workstream_id: s.report.workstream_id,
            workstreams: s.workstream,
          },
        }));
      }
      const r = run as any;
      if (r.scope_type === "report") {
        return (await supabase
          .from("scenarios")
          .select("id, title, type, criticality, report_id, reports(id, name, workstream_id, workstreams(id, name))")
          .eq("report_id", r.scope_id)).data ?? [];
      }
      if (r.scope_type === "scenario") {
        return (await supabase
          .from("scenarios")
          .select("id, title, type, criticality, report_id, reports(id, name, workstream_id, workstreams(id, name))")
          .eq("id", r.scope_id)).data ?? [];
      }
      if (r.scope_type === "workstream") {
        const { data: reps } = await supabase.from("reports").select("id").eq("workstream_id", r.scope_id);
        const repIds = (reps || []).map((x: any) => x.id);
        if (!repIds.length) return [];
        return (await supabase
          .from("scenarios")
          .select("id, title, type, criticality, report_id, reports(id, name, workstream_id, workstreams(id, name))")
          .in("report_id", repIds)
          .eq("deferred", false)).data ?? [];
      }
      return [];
    },
    refetchInterval: isRunning ? 3000 : false,
  });

  const merged = useMemo(() => [
    ...(results || []),
    ...runningScopePlaceholders(
      run as any,
      results || [],
      scopeScenariosFailed ? undefined : scopeScenarios,
      id,
    ),
  ], [results, scopeScenarios, scopeScenariosFailed, id, run]);

  // Sorted stable ids — growing mid-run only adds queries; does not refetch peers.
  const scenarioIds = useMemo(
    () =>
      Array.from(
        new Set((merged || []).map((result: any) => result.scenario_id).filter(Boolean)),
      ).sort() as string[],
    [merged],
  );
  // One GET /runs/{id}/assertion-specs (fallback: per-scenario scripts on older APIs).
  const {
    data: assertionSpecs = {},
    isFetched: assertionSpecsFetched,
  } = useQuery({
    queryKey: ["run-assertion-specs", id, rtb, scenarioIds.join(",")],
    enabled: !!id && scenarioIds.length > 0,
    staleTime: SCENARIO_SCRIPT_STALE_MS,
    queryFn: async () => {
      if (rtb && id) return fetchRunAssertionSpecsForRun(id, scenarioIds);
      return fetchRunAssertionSpecs(scenarioIds);
    },
  });
  // Specs gate: deriving with {} compares every actual/expected key and coerces
  // unmatched rows to fail, so the status bar flashes all-failed until specs land.
  const assertionSpecsReady = scenarioIds.length === 0 || assertionSpecsFetched;

  const workstreams = useMemo(() => {
    const m = new Map<string, string>();
    for (const r of merged || []) {
      const ws = (r as any).scenarios?.reports?.workstreams;
      if (ws?.id) m.set(ws.id, ws.name);
    }
    return Array.from(m, ([id, name]) => ({ id, name }));
  }, [merged]);

  const reports = useMemo(() => {
    const m = new Map<string, { id: string; name: string; workstream_id: string }>();
    for (const r of merged || []) {
      const rep = (r as any).scenarios?.reports;
      if (rep?.id) m.set(rep.id, { id: rep.id, name: rep.name, workstream_id: rep.workstream_id });
    }
    return Array.from(m.values()).filter((r) => wsId === "all" || r.workstream_id === wsId);
  }, [merged, wsId]);

  const withDerivedStatus = useMemo(() => {
    if (!assertionSpecsReady) {
      return (merged || []).map((row: any) => {
        const stored =
          row.status === "pass" || row.status === "fail" || row.status === "pending"
            ? row.status
            : "pending";
        return { ...row, derivedStatus: stored, executionOutcome: stored };
      });
    }
    return deriveRunResults(merged || [], assertionSpecs);
  }, [merged, assertionSpecs, assertionSpecsReady]);

  const filtered = useMemo(() => {
    const q = search.toLowerCase().trim();
    return (withDerivedStatus || []).filter((r: any) => {
      const s = r.scenarios;
      if (status !== "all" && r.derivedStatus !== status) return false;
      if (criticality !== "all") {
        const c = (r.criticality || s?.criticality || "medium").toLowerCase();
        if (c !== criticality) return false;
      }
      if (wsId !== "all" && s?.reports?.workstream_id !== wsId) return false;
      if (reportId !== "all" && s?.report_id !== reportId) return false;
      if (!q) return true;
      return (
        s?.title?.toLowerCase().includes(q) ||
        s?.reports?.name?.toLowerCase().includes(q) ||
        s?.reports?.workstreams?.name?.toLowerCase().includes(q) ||
        r.analysis?.toLowerCase().includes(q)
      );
    });
  }, [withDerivedStatus, search, status, wsId, reportId, criticality]);

  const counts = useMemo(() => {
    // Opened for one screen (e.g. from the Dashboard): count only that screen's cases.
    return countRunCases(reportId === "all" ? withDerivedStatus
      : withDerivedStatus.filter((r: any) => r.scenarios?.report_id === reportId));
  }, [withDerivedStatus, reportId]);
  // Header totals are case/scenario totals. Filter combinations remain visible
  // inside each case card but do not inflate the run counters.
  const displayedCounts = counts;
  const displayedRunStatus = run ? presentedRunStatus(run, counts) : undefined;
  const canExportExcel =
    isRunExportable(run) &&
    assertionSpecsReady &&
    (withDerivedStatus || []).some((r: any) => r.scenario_id);
  const durationBounds = useMemo(
    () => effectiveRunBounds(run as any, results || []),
    [run, results],
  );
  return (
    <AppLayout>
      <div className="p-8 space-y-6">
        <div className="flex items-start justify-between gap-4">
          <div>
            <h1 className="text-2xl font-semibold flex items-center gap-3">
              Run <span className="mono text-base text-muted-foreground">{id?.slice(0, 8)}</span>
              {displayedRunStatus && <StatusChip status={displayedRunStatus} />}
            </h1>
            <div className="text-sm mt-1 flex flex-wrap items-center gap-1.5">
              <span className="rounded border border-border bg-secondary/40 px-2 py-0.5 text-foreground font-medium">
                Total cases: {displayedCounts.pass + displayedCounts.fail + displayedCounts.pending}
              </span>
              <span className="rounded border border-emerald-500/30 bg-emerald-500/15 px-2 py-0.5 text-emerald-600 dark:text-emerald-400 font-medium">
                {displayedCounts.pass} passed
              </span>
              <span className="rounded border border-destructive/30 bg-destructive/15 px-2 py-0.5 text-destructive font-medium">
                {displayedCounts.fail} failed
              </span>
              <span className="rounded border border-slate-300 bg-slate-100 px-2 py-0.5 text-slate-600 dark:border-slate-600 dark:bg-slate-700/30 dark:text-slate-300 font-medium">
                {displayedCounts.pending} pending
              </span>
              <span className="rounded border border-amber-400/50 bg-amber-100 px-2 py-0.5 text-amber-800 dark:bg-amber-400/15 dark:text-amber-200 font-medium">
                {isRunning ? "Elapsed" : "Duration"}: {formatRunDuration(
                  durationBounds.startedAt,
                  isRunning ? null : durationBounds.finishedAt,
                )}
              </span>
            </div>
          </div>
          <div className="flex items-center gap-2">
            <Button
              variant="outline"
              size="sm"
              disabled={!canExportExcel}
              title={
                isRunning
                  ? "Export is available after the run completes"
                  : !isRunExportable(run)
                  ? "Export is available when the run has completed"
                  : !assertionSpecsReady
                  ? "Loading result details…"
                  : !(withDerivedStatus || []).some((r: any) => r.scenario_id)
                  ? "No scenario results to export"
                  : "Download run results as Excel (one sheet per scenario)"
              }
              onClick={() => {
                try {
                  // Export unfiltered run results so the workbook matches the full run.
                  const realResults = (withDerivedStatus || []).filter(
                    (r: any) => r.scenario_id && !String(r.id || "").startsWith("pending-"),
                  );
                  const { scenarioCount } = exportRunToExcel({
                    runId: id,
                    results: realResults,
                    assertionSpecs,
                  });
                  toast({
                    title: "Excel exported",
                    description: `${scenarioCount} scenario sheet${scenarioCount === 1 ? "" : "s"}`,
                  });
                } catch (err: unknown) {
                  toast({
                    title: "Export failed",
                    description: (err as Error)?.message || "Failed",
                    variant: "destructive",
                  });
                }
              }}
            >
              <Download className="h-4 w-4 mr-1" /> Export Excel
            </Button>
            {isRunning ? (
              <Button
                variant="outline"
                size="sm"
                onClick={async () => {
                  if (!confirm("Cancel this run?")) return;
                  try {
                    if (rtb) {
                      await cancelRun(id!, "runs_ui");
                    } else {
                      const curSummary = (run as any)?.summary || {};
                      const { error } = await supabase
                        .from("runs")
                        .update({
                          status: "cancelled",
                          finished_at: new Date().toISOString(),
                          summary: { ...curSummary, in_progress: false, cancelled: true },
                        })
                        .eq("id", id!);
                      if (error) throw error;
                    }
                    toast({ title: "Run cancelled" });
                    queryClient.invalidateQueries({ queryKey: ["run", id] });
                    queryClient.invalidateQueries({ queryKey: ["active-execution-locks"] });
                  } catch (err: unknown) {
                    const msg =
                      err instanceof ApiError ? err.code : (err as Error)?.message || "Failed";
                    toast({ title: "Failed to cancel", description: msg, variant: "destructive" });
                  }
                }}
                className="text-destructive border-destructive/40 hover:bg-destructive/10"
              >
                <XCircle className="h-4 w-4 mr-1" /> Cancel run
              </Button>
            ) : (
              <Button
                variant="outline"
                size="sm"
                onClick={async () => {
                  try {
                    if (rtb) {
                      const preview = await fetchRunDeletePreview(id!);
                      const c = preview.result_counts;
                      if (
                        !confirm(
                          `Delete run ${id?.slice(0, 8)}? ${c.total} results (${c.pass} pass / ${c.fail} fail / ${c.pending} pending). This cannot be undone.`,
                        )
                      ) {
                        return;
                      }
                      if (!preview.can_delete) {
                        toast({
                          title: "Cannot delete",
                          description: preview.blocking_reason || "run_active",
                          variant: "destructive",
                        });
                        return;
                      }
                      await deleteRun(id!);
                    } else {
                      if (
                        !confirm(
                          `Delete run ${id?.slice(0, 8)} and all its results? This cannot be undone.`,
                        )
                      ) {
                        return;
                      }
                      const { error } = await supabase.from("runs").delete().eq("id", id!);
                      if (error) throw error;
                    }
                    toast({ title: "Run deleted" });
                    queryClient.invalidateQueries({ queryKey: ["all-runs"] });
                    queryClient.invalidateQueries({ queryKey: ["run-meta"] });
                    queryClient.invalidateQueries({ queryKey: ["scenario-results"] });
                    queryClient.invalidateQueries({ queryKey: ["runs-report"] });
                    navigate("/runs");
                  } catch (err: unknown) {
                    const msg =
                      err instanceof ApiError ? err.code : (err as Error)?.message || "Failed";
                    toast({ title: "Failed to delete run", description: msg, variant: "destructive" });
                  }
                }}
                className="text-destructive border-destructive/40 hover:bg-destructive/10"
              >
                <Trash2 className="h-4 w-4 mr-1" /> Delete run
              </Button>
            )}
          </div>
        </div>

        {(run as any)?.summary?.error && !(results || []).length && (
          <Card className="border-destructive/40 bg-destructive/5">
            <CardContent className="p-3 text-sm text-destructive">
              {(run as any).summary.error}
            </CardContent>
          </Card>
        )}


        <div className="flex gap-2 flex-wrap items-center">
          <Input
            placeholder="Search scenario, report, analysis…"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            className="max-w-sm"
          />
          <Select value={wsId} onValueChange={(v) => { setWsId(v); setReportId("all"); }}>
            <SelectTrigger className="w-48"><SelectValue /></SelectTrigger>
            <SelectContent>
              <SelectItem value="all">All reports</SelectItem>
              {workstreams.map((w) => (
                <SelectItem key={w.id} value={w.id}>{w.name}</SelectItem>
              ))}
            </SelectContent>
          </Select>
          <Select value={reportId} onValueChange={setReportId}>
            <SelectTrigger className="w-56"><SelectValue /></SelectTrigger>
            <SelectContent>
              <SelectItem value="all">All reports</SelectItem>
              {reports.map((r) => (
                <SelectItem key={r.id} value={r.id}>{r.name}</SelectItem>
              ))}
            </SelectContent>
          </Select>
          <Select value={status} onValueChange={setStatus}>
            <SelectTrigger className="w-40"><SelectValue /></SelectTrigger>
            <SelectContent>
              <SelectItem value="all">All statuses</SelectItem>
              <SelectItem value="pass">Pass</SelectItem>
              <SelectItem value="fail">Fail</SelectItem>
              <SelectItem value="pending">Pending</SelectItem>
            </SelectContent>
          </Select>
          <Select value={criticality} onValueChange={setCriticality}>
            <SelectTrigger className="w-40"><SelectValue /></SelectTrigger>
            <SelectContent>
              <SelectItem value="all">All criticality</SelectItem>
              <SelectItem value="critical">Critical</SelectItem>
              <SelectItem value="high">High</SelectItem>
              <SelectItem value="medium">Medium</SelectItem>
              <SelectItem value="low">Low</SelectItem>
            </SelectContent>
          </Select>
        </div>

        <RunTimingCard run={run} results={results || []} />

        <Card>
          <CardContent className="p-2 space-y-1">
            {(() => {
              // Group filtered results by scenario_id; failed cases first on brand runs.
              const order: string[] = [];
              const groups = new Map<string, any[]>();
              for (const r of filtered as any[]) {
                if (!groups.has(r.scenario_id)) {
                  groups.set(r.scenario_id, []);
                  order.push(r.scenario_id);
                }
                groups.get(r.scenario_id)!.push(r);
              }
              order.sort((a, b) => {
                const rank = (sid: string) => {
                  const rows = groups.get(sid) || [];
                  if (rows.some((r) => r.derivedStatus === "fail")) return 0;
                  if (rows.some((r) => r.derivedStatus === "pending")) return 1;
                  return 2;
                };
                return rank(a) - rank(b);
              });
              return order.map((sid) => {
                const group = groups.get(sid)!;
                const s = group[0].scenarios;
                const meta = s
                  ? `${s.reports?.workstreams?.name || "—"} / ${s.reports?.name || "—"} · ${s.type || "—"} · ${s.criticality}`
                  : undefined;
                return (
                  <RunScenarioCard
                    key={sid}
                    scenarioId={sid}
                    scenarioTitle={s?.title || "(deleted scenario)"}
                    scenarioType={s?.type || "warehouse_match"}
                    scenarioMeta={meta}
                    // undefined = specs query still in flight (table must not
                    // all-key derive). null = fetch done but this scenario had
                    // no script row — keep stored status, do not invent fails.
                    assertionSpec={
                      assertionSpecsReady
                        ? Object.prototype.hasOwnProperty.call(assertionSpecs, sid)
                          ? assertionSpecs[sid]
                          : null
                        : undefined
                    }
                    results={group}
                    defaultOpen={false}
                    onChanged={refetch}
                  />
                );
              });
            })()}
            {!filtered.length && <div className="text-sm text-muted-foreground p-4 text-center">No results match.</div>}
          </CardContent>
        </Card>

      </div>
    </AppLayout>
  );
}
