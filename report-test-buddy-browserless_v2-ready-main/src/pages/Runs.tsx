import { useMemo, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { supabase } from "@/integrations/supabase/client";
import { isRtbAuth } from "@/lib/authMode";
import {
  cancelRun,
  deleteRun as deleteRunApi,
  fetchRunDeletePreview,
  fetchRunResults,
  fetchRuns,
  type RunRow,
} from "@/api/runs";
import { ApiError } from "@/api/client";
import { fetchScreensTree } from "@/api/screens";
import { AppLayout } from "@/components/AppLayout";
import { Card, CardContent } from "@/components/ui/card";
import { Link, useSearchParams } from "react-router-dom";
import { StatusChip } from "@/components/StatusChip";
import { Input } from "@/components/ui/input";
import { Button } from "@/components/ui/button";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { XCircle, Trash2 } from "lucide-react";
import { toast } from "@/hooks/use-toast";
import { fetchRunAssertionSpecs, fetchRunAssertionSpecsForRun, fetchRunTestResults } from "@/lib/runTestResults";
import {
  countRunCases,
  deriveRunResults,
  matchesRunOutcome,
  presentedRunStatus,
} from "@/lib/runPresentation";

function countsFromApiRun(run: RunRow) {
  const c = run.result_counts;
  return {
    pass: c?.pass ?? 0,
    fail: c?.fail ?? 0,
    pending: c?.pending ?? 0,
    total: c?.total ?? 0,
  };
}

/** Re-derive Checks for runs whose API counts still leave pending rows — matches Run Detail. */
async function refineRtbRunCounts(runIds: string[]) {
  const out: Record<string, ReturnType<typeof countRunCases>> = {};
  const chunkSize = 5;
  for (let i = 0; i < runIds.length; i += chunkSize) {
    const chunk = runIds.slice(i, i + chunkSize);
    await Promise.all(
      chunk.map(async (id) => {
        const res = await fetchRunResults(id, { include_payloads: true, limit: 2000 });
        const items = (res.items || []).map((row) => ({
          ...row,
          scenarios: { type: row.scenario_type },
        }));
        const scenarioIds = items.map((r) => String(r.scenario_id || ""));
        const specs = await fetchRunAssertionSpecsForRun(id, scenarioIds);
        out[id] = countRunCases(deriveRunResults(items, specs));
      }),
    );
  }
  return out;
}

export default function Runs() {
  const rtb = isRtbAuth();
  const queryClient = useQueryClient();
  const [params, setParams] = useSearchParams();
  const status = params.get("status");
  const [search, setSearch] = useState("");
  const [wsId, setWsId] = useState("all");
  const [reportId, setReportId] = useState("all");

  const { data: workstreams } = useQuery({
    queryKey: ["ws-list"],
    enabled: !rtb,
    queryFn: async () => (await supabase.from("workstreams").select("id, name")).data ?? [],
  });
  const { data: reports } = useQuery({
    queryKey: ["reports-list"],
    enabled: !rtb,
    queryFn: async () =>
      (await supabase.from("reports").select("id, name, workstream_id")).data ?? [],
  });
  const { data: scenarios } = useQuery({
    queryKey: ["run-count-scenarios"],
    enabled: !rtb,
    queryFn: async () =>
      (await supabase.from("scenarios").select("id, report_id, deferred")).data ?? [],
  });

  const { data: screensTree } = useQuery({
    queryKey: ["screens-tree-runs"],
    enabled: rtb,
    queryFn: () => fetchScreensTree({ limit: 2000 }),
  });

  const { data: runs, error: runsError, isPending: runsLoading, refetch: refetchRuns } = useQuery({
    queryKey: ["all-runs", rtb],
    queryFn: async () => {
      if (rtb) {
        const res = await fetchRuns({ limit: 200 });
        return res.items;
      }
      const { data, error } = await supabase.from("runs").select("*").order("started_at", { ascending: false }).limit(200);
      if (error) throw error;
      return data ?? [];
    },
    refetchInterval: (query) =>
      ((query.state.data as any[]) || []).some((run: any) => run.status === "running") ? 3000 : false,
    staleTime: 0,
    refetchOnMount: "always",
  });

  const rtbRunMeta = useMemo(() => {
    if (!rtb || !runs?.length) return {};
    const screens = screensTree?.screens || [];
    const wsList = screensTree?.workstreams || [];
    const screenById = new Map(screens.map((s) => [s.id, s]));
    const wsById = new Map(wsList.map((w) => [w.id, w]));
    const map: Record<string, {
      ws: Set<string>;
      reports: Set<string>;
      labels: Set<string>;
    }> = {};
    for (const run of runs as RunRow[]) {
      const m = (map[run.id] ||= { ws: new Set(), reports: new Set(), labels: new Set() });
      if (run.scope_type === "workstream" && run.scope_id) {
        m.ws.add(run.scope_id);
        const name = wsById.get(run.scope_id)?.name;
        if (name) m.labels.add(name.toLowerCase());
      } else if (run.scope_type === "report" && run.scope_id) {
        m.reports.add(run.scope_id);
        const rep = screenById.get(run.scope_id);
        if (rep?.workstream_id) m.ws.add(rep.workstream_id);
        const wsName = rep?.workstream_name || wsById.get(rep?.workstream_id || "")?.name || "";
        if (rep?.name) m.labels.add(`${wsName} / ${rep.name}`.toLowerCase());
      }
    }
    return map;
  }, [rtb, runs, screensTree]);

  const wsOptions = rtb
    ? screensTree?.workstreams ?? []
    : workstreams ?? [];
  const reportOptions = rtb
    ? (screensTree?.screens || []).map((s) => ({
        id: s.id,
        name: s.name,
        workstream_id: s.workstream_id,
      }))
    : reports ?? [];

  // Build run_id → set of {workstream_id, report_id, report_name, ws_name} from test_results
  const { data: runMetaSb, isPending: resultsLoading, error: resultsError } = useQuery({
    queryKey: ["run-meta", (runs || []).map((run) => run.id)],
    enabled: !rtb && !!runs?.length,
    staleTime: 0,
    refetchOnMount: "always",
    refetchInterval: (runs || []).some((run: any) => run.status === "running") ? 3000 : false,
    queryFn: async () => {
      const ids = (runs || []).map((r: any) => r.id);
      const data = await fetchRunTestResults(ids);
       const specs = await fetchRunAssertionSpecs(data.map((row) => row.scenario_id));
      const map: Record<string, {
        ws: Set<string>;
        reports: Set<string>;
        labels: Set<string>;
        cases: Map<string, Array<"pass" | "fail" | "pending">>;
      }> = {};
      for (const row of deriveRunResults(data, specs)) {
        const rep: any = (row as any).scenarios?.reports;
        if (!rep) continue;
        const m = (map[(row as any).run_id] ||= {
          ws: new Set(), reports: new Set(), labels: new Set(), cases: new Map(),
        });
        if (rep.workstream_id) m.ws.add(rep.workstream_id);
        m.reports.add(rep.id);
        m.labels.add(`${rep.workstreams?.name || ""} / ${rep.name}`.toLowerCase());
        const scenarioId = String((row as any).scenario_id || "");
        if (scenarioId) {
          const statuses = m.cases.get(scenarioId) || [];
          statuses.push(
            row.derivedStatus,
          );
          m.cases.set(scenarioId, statuses);
        }
      }
      return map;
    },
  });

  // Remote/unpatched APIs leave payload-error rows as pending in result_counts while
  // Run Detail promotes them to fail. Re-derive only those runs (same FE rules).
  const pendingRefineIds = useMemo(
    () =>
      (runs || [])
        .filter(
          (r: RunRow) =>
            !(r.summary as { parent_run_id?: string } | null)?.parent_run_id
            && (r.result_counts?.pending ?? 0) > 0,
        )
        .map((r: RunRow) => r.id),
    [runs],
  );

  const { data: rtbRefinedCounts } = useQuery({
    queryKey: ["rtb-run-counts-refined", pendingRefineIds],
    enabled: rtb && pendingRefineIds.length > 0,
    staleTime: 30_000,
    queryFn: () => refineRtbRunCounts(pendingRefineIds),
  });

  const runMeta = rtb ? rtbRunMeta : runMetaSb;
  const resultsLoadingDisplay = rtb ? false : resultsLoading;
  const resultsErrorDisplay = rtb ? null : resultsError;

  const caseCounts = (run: any) => {
    if (rtb) return rtbRefinedCounts?.[run.id] ?? countsFromApiRun(run as RunRow);
    const m = runMeta?.[run.id];
    const caseStatus = new Map<string, "pass" | "fail" | "pending">();
    for (const [scenarioId, statuses] of m?.cases || []) {
      caseStatus.set(
        scenarioId,
        statuses.includes("fail") ? "fail" : statuses.includes("pending") ? "pending" : "pass",
      );
    }
    const reportIds = run.scope_type === "workstream"
      ? new Set((reports || []).filter((r: any) => r.workstream_id === run.scope_id).map((r: any) => r.id))
      : new Set(run.scope_type === "report" ? [run.scope_id] : []);
    const scopedScenarioIds = run.scope_type === "scenario"
      ? [run.scope_id]
      : (scenarios || [])
          .filter((s: any) => !s.deferred && reportIds.has(s.report_id))
          .map((s: any) => s.id);
    for (const scenarioId of run.status === "running" ? scopedScenarioIds : []) {
      if (!caseStatus.has(scenarioId)) caseStatus.set(scenarioId, "pending");
    }
    let pass = 0, fail = 0, pending = 0;
    for (const value of caseStatus.values()) {
      if (value === "pass") pass++;
      else if (value === "fail") fail++;
      else pending++;
    }
    return { pass, fail, pending, total: caseStatus.size };
  };

  const filtered = useMemo(() => {
    const q = search.toLowerCase().trim();
    return (runs || []).filter((r: any) => {
      // Brand (workstream) fan-out creates one child report run per screen with
      // summary.parent_run_id. Those belong under the brand run detail — not as
      // separate top-level rows on the Runs list.
      if (r.summary?.parent_run_id) return false;
      const counts = caseCounts(r);
      if (!matchesRunOutcome(r, counts, status)) return false;
      const m = runMeta?.[r.id];
      if (wsId !== "all" && !m?.ws.has(wsId)) return false;
      if (reportId !== "all" && !m?.reports.has(reportId)) return false;
      if (!q) return true;
      if (r.id.toLowerCase().includes(q)) return true;
      if (r.trigger_source?.toLowerCase().includes(q)) return true;
      if (r.scope_type?.toLowerCase().includes(q)) return true;
      for (const lbl of m?.labels || []) if (lbl.includes(q)) return true;
      return false;
    });
  }, [runs, runMeta, reportOptions, scenarios, status, wsId, reportId, search, rtb]);

  const setStatus = (s: string | null) => {
    const next = new URLSearchParams(params);
    if (s) next.set("status", s);
    else next.delete("status");
    setParams(next);
  };

  const deleteRun = async (runId: string, e?: React.MouseEvent) => {
    e?.preventDefault();
    e?.stopPropagation();
    try {
      if (rtb) {
        const preview = await fetchRunDeletePreview(runId);
        const c = preview.result_counts;
        const msg = `Delete run ${runId.slice(0, 8)}? ${c.total} results (${c.pass} pass / ${c.fail} fail / ${c.pending} pending). This cannot be undone.`;
        if (!confirm(msg)) return;
        if (!preview.can_delete) {
          toast({ title: "Cannot delete", description: preview.blocking_reason || "run_active", variant: "destructive" });
          return;
        }
        await deleteRunApi(runId);
      } else {
        if (!confirm(`Delete run ${runId.slice(0, 8)} and all its results? This cannot be undone.`)) return;
        const { error } = await supabase.from("runs").delete().eq("id", runId);
        if (error) throw error;
      }
      toast({ title: "Run deleted" });
      queryClient.invalidateQueries({ queryKey: ["all-runs"] });
      queryClient.invalidateQueries({ queryKey: ["run-meta"] });
      queryClient.invalidateQueries({ queryKey: ["scenario-results"] });
      queryClient.invalidateQueries({ queryKey: ["runs-report"] });
    } catch (err: unknown) {
      const msg = err instanceof ApiError ? err.code : (err as Error)?.message || "Failed";
      toast({ title: "Failed to delete run", description: msg, variant: "destructive" });
    }
  };

  const filteredReports = reportOptions.filter((r: any) => wsId === "all" || r.workstream_id === wsId);

  return (
    <AppLayout>
      <div className="p-8">
        <div className="flex items-center justify-between mb-4">
          <h1 className="text-2xl font-bold italic">Runs</h1>
        </div>

        <div className="flex gap-2 flex-wrap items-center mb-4">
          <div className="rounded-md border bg-muted/40 px-3 py-2 text-xs font-semibold text-foreground mono">
            {runsError ? "Runs unavailable" : runsLoading ? "Loading runs…" : `${filtered.length} runs`}
          </div>
          <Input
            placeholder="Search id, workstream, report, trigger…"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            className="max-w-sm font-semibold placeholder:font-semibold"
          />
          <Select value={wsId} onValueChange={(v) => { setWsId(v); setReportId("all"); }}>
            <SelectTrigger className="w-48"><SelectValue /></SelectTrigger>
            <SelectContent>
              <SelectItem value="all">All reports</SelectItem>
              {wsOptions.map((w: any) => (
                <SelectItem key={w.id} value={w.id}>{w.name}</SelectItem>
              ))}
            </SelectContent>
          </Select>
          <Select value={reportId} onValueChange={setReportId}>
            <SelectTrigger className="w-56"><SelectValue /></SelectTrigger>
            <SelectContent>
              <SelectItem value="all">All reports</SelectItem>
              {filteredReports.map((r: any) => (
                <SelectItem key={r.id} value={r.id}>{r.name}</SelectItem>
              ))}
            </SelectContent>
          </Select>
          <Select value={status || "all"} onValueChange={(value) => setStatus(value === "all" ? null : value)}>
            <SelectTrigger className="w-40"><SelectValue /></SelectTrigger>
            <SelectContent>
              <SelectItem value="all">All statuses</SelectItem>
              <SelectItem value="pass">Passing</SelectItem>
              <SelectItem value="fail">Failing</SelectItem>
              <SelectItem value="running">Running</SelectItem>
              <SelectItem value="cancelled">Cancelled</SelectItem>
            </SelectContent>
          </Select>
        </div>

        <Card>
          <CardContent className="space-y-1 overflow-x-auto p-0">
            {runsError && <div role="alert" className="flex items-center gap-3 p-3 text-sm text-destructive">Unable to load runs.<Button variant="outline" size="sm" onClick={() => refetchRuns()}>Retry</Button></div>}
            {resultsErrorDisplay && <div role="alert" className="p-3 text-sm text-destructive">Unable to load run results. Please refresh to try again.</div>}
            <div className="grid min-w-[850px] grid-cols-[90px_minmax(180px,1fr)_90px_140px_190px_110px_28px] items-center gap-3 rounded-t-xl border-b bg-slate-100 px-3 py-3 text-xs font-bold text-slate-600 dark:bg-slate-800 dark:text-slate-200">
              <span>Run ID</span>
              <span>Description</span>
              <span>Checks</span>
              <span>Run Type</span>
              <span>Date &amp; Time</span>
              <span>Status</span>
              <span aria-hidden="true" />
            </div>
            {filtered.map((r: any) => {
              const m = runMeta?.[r.id];
              const counts = caseCounts(r);
              const reportsById = new Map(reportOptions.map((x: any) => [x.id, x]));
              const wsById = new Map(wsOptions.map((x: any) => [x.id, x]));
              let labels = Array.from(m?.labels || []).slice(0, 2).join(", ");
              if (!labels && r.scope_type === "report") {
                const rep: any = reportsById.get(r.scope_id);
                if (rep) {
                  const ws: any = wsById.get(rep.workstream_id);
                  labels = `${ws?.name || "—"} / ${rep.name}`;
                }
              } else if (!labels && r.scope_type === "workstream") {
                const ws: any = wsById.get(r.scope_id);
                if (ws) labels = ws.name;
              }
              return (
                <Link
                  key={r.id}
                  to={`/runs/${r.id}`}
                  className="grid min-w-[850px] grid-cols-[90px_minmax(180px,1fr)_90px_140px_190px_110px_28px] items-center gap-3 hover:bg-secondary/40 rounded px-2 py-2 text-sm"
                >
                  <span className="mono text-xs">{r.id.slice(0, 8)}</span>
                  <span className="text-xs text-muted-foreground min-w-0 truncate">
                    {labels || r.scope_type}
                  </span>
                  <span className="text-xs whitespace-nowrap flex items-center gap-1">
                    <span className="text-emerald-600 dark:text-emerald-400 font-medium">
                      {resultsLoadingDisplay || resultsErrorDisplay ? "—" : counts.pass}✓
                    </span>
                    <span className="text-muted-foreground">/</span>
                    <span className="text-destructive font-medium">
                      {resultsLoadingDisplay || resultsErrorDisplay ? "—" : counts.fail}✗
                    </span>
                  </span>
                  <span className="text-xs text-muted-foreground whitespace-nowrap">{r.trigger_source}</span>
                  <span className="text-xs text-muted-foreground whitespace-nowrap">
                    {new Date(r.started_at!).toLocaleString()}
                  </span>
                  <StatusChip status={resultsLoadingDisplay || resultsErrorDisplay ? "pending" : presentedRunStatus(r, counts)} />
                  {r.status === "running" ? (
                    <button
                      title="Cancel run"
                      className="text-destructive hover:text-destructive/80 disabled:opacity-40"
                      onClick={async (e) => {
                        e.preventDefault();
                        e.stopPropagation();
                        if (!confirm(`Cancel run ${r.id.slice(0, 8)}?`)) return;
                        try {
                          if (rtb) {
                            await cancelRun(r.id, "runs_ui");
                          } else {
                            const curSummary = (r.summary as any) || {};
                            const { error } = await supabase
                              .from("runs")
                              .update({
                                status: "cancelled",
                                finished_at: new Date().toISOString(),
                                summary: { ...curSummary, in_progress: false, cancelled: true },
                              })
                              .eq("id", r.id);
                            if (error) throw error;
                          }
                          toast({ title: "Run cancelled" });
                          queryClient.invalidateQueries({ queryKey: ["all-runs"] });
                          queryClient.invalidateQueries({ queryKey: ["active-execution-locks"] });
                        } catch (err: unknown) {
                          const msg =
                            err instanceof ApiError ? err.code : (err as Error)?.message || "Failed";
                          toast({ title: "Failed to cancel", description: msg, variant: "destructive" });
                        }
                      }}
                    >
                      <XCircle className="h-4 w-4" />
                    </button>
                  ) : (
                    <button
                      onClick={(e) => deleteRun(r.id, e)}
                      title="Delete run"
                      className="text-muted-foreground hover:text-destructive disabled:opacity-40"
                    >
                      <Trash2 className="h-4 w-4" />
                    </button>
                  )}
                </Link>
              );
            })}
            {!runsError && !runsLoading && !filtered.length && <div className="p-4 text-sm text-muted-foreground">No runs match.</div>}
          </CardContent>
        </Card>
      </div>
    </AppLayout>
  );
}
