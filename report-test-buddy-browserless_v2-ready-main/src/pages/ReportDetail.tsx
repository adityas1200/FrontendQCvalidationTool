import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import { supabase } from "@/integrations/supabase/client";
import { invokeFunction } from "@/lib/functions";
import { isRtbAuth } from "@/lib/authMode";
import {
  fetchScreenDetail,
  fetchScreenRuns,
  fetchScreenScenarios,
  createScenario,
  patchScenario,
  deleteScenarioApi,
  duplicateScenarioApi,
  previewDeleteScenario,
  previewDeleteScreen,
  deleteScreenApi,
  duplicateScreenApi,
  deleteRunApi,
  enqueueGenerateScenarios,
  formatDeleteCounts,
  fetchScreensTree,
} from "@/api/screens";
import { pollJobUntilDone } from "@/api/jobs";
import { enqueueOrchestrate, orchestrateStartErrorMessage } from "@/api/orchestrate";
import { ApiError } from "@/api/client";
import { useParams, Link } from "react-router-dom";
import { AppLayout } from "@/components/AppLayout";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { StatusChip } from "@/components/StatusChip";
import { toast } from "sonner";
import { Play, Sparkles, Pencil, Trash2, Plus, ChevronRight, Loader2, Copy } from "lucide-react";
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from "@/components/ui/tooltip";
import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { ReportDialog } from "./Reports";
import { ConcurrencySelect, useOrchestrateConcurrency } from "@/components/ConcurrencySelect";
import { duplicateReport, duplicateScenario } from "@/lib/duplicateEntities";
import { deleteReport, deleteScenario, deleteReportConfirm, deleteScenarioConfirm } from "@/lib/deleteEntities";
import { useExecutionLocks } from "@/hooks/useExecutionLocks";

const CRIT = ["low", "medium", "high", "critical"];

export default function ReportDetail() {
  const { id } = useParams();
  const qc = useQueryClient();
  const rtb = isRtbAuth();
  const executionLocks = useExecutionLocks();

  const { data: report } = useQuery({
    queryKey: ["report", id, rtb],
    queryFn: async () => {
      if (rtb) {
        const d = await fetchScreenDetail(id!);
        return {
          ...d,
          workstreams: { name: d.workstream_name },
        };
      }
      const { data: r } = await supabase.from("reports").select("*").eq("id", id!).maybeSingle();
      if (!r) return null;
      const { data: ws } = await supabase.from("workstreams").select("name").eq("id", r.workstream_id).maybeSingle();
      return { ...r, workstreams: ws };
    },
  });
  const { data: scenarios } = useQuery({
    queryKey: ["scenarios", id, rtb],
    queryFn: async () => {
      if (rtb) {
        const res = await fetchScreenScenarios(id!, { include_deferred: true, limit: 2000 });
        return res.items;
      }
      return (await supabase.from("scenarios").select("*").eq("report_id", id!).order("created_at")).data ?? [];
    },
  });
  const { data: runs } = useQuery({
    queryKey: ["runs-report", id, rtb],
    enabled: !!id,
    queryFn: async () => {
      if (rtb) {
        // Part 3a: report-scoped only (scope_type AND scope_id).
        const res = await fetchScreenRuns(id!, {
          scope_type: "report",
          scope_id: id!,
          limit: 100,
        });
        return res.items;
      }
      const wsId = (report as any)?.workstream_id;
      const filter = wsId
        ? `and(scope_type.eq.report,scope_id.eq.${id}),and(scope_type.eq.workstream,scope_id.eq.${wsId})`
        : `and(scope_type.eq.report,scope_id.eq.${id})`;
      return (await supabase.from("runs").select("*").or(filter).order("started_at", { ascending: false })).data ?? [];
    },
    refetchInterval: (q) =>
      (q.state.data as any[] | undefined)?.some((r) => r.status === "running") ? 3000 : false,
    staleTime: 0,
    refetchOnMount: "always",
  });

  const [tab, setTab] = useState("scenarios");
  const [genContext, setGenContext] = useState("");
  const { concurrency, setConcurrency } = useOrchestrateConcurrency();
  const genScenarios = useMutation({
    mutationFn: async () => {
      if (rtb) {
        const { job_id } = await enqueueGenerateScenarios(id!, genContext);
        const st = await pollJobUntilDone(job_id);
        if (st.status !== "succeeded") {
          throw new ApiError(400, st.error_code || "scenario_generation_failed");
        }
        if (!st.result_ref) return { inserted: 0, generated: 0, skipped: [], generated_titles: [] };
        try {
          return JSON.parse(st.result_ref) as any;
        } catch {
          throw new ApiError(400, "llm_bad_output");
        }
      }
      const { data, error } = await invokeFunction("agent-scenarios", { report_id: id, context: genContext });
      if (error) throw error;
      return data as any;
    },
    onSuccess: (data: any) => {
      const inserted = Number(data?.inserted || 0);
      const generated = Number(data?.generated || 0);
      if (inserted > 0) {
        toast.success(`${inserted} scenario${inserted === 1 ? "" : "s"} generated`);
        setGenContext("");
      } else if (generated > 0) {
        toast.warning("Scenario suggestions were created, but none could be saved. Review the returned errors.");
      } else {
        toast.info("No new scenario was generated. The request may already be covered or needs more specific labels.");
      }
      qc.invalidateQueries({ queryKey: ["scenarios", id] });
    },
    onError: (e: any) => toast.error(e instanceof ApiError ? e.message : (e?.message || "Scenario generation failed")),
  });
  const runSuite = useMutation({
    mutationFn: async () => {
      if (rtb) {
        return enqueueOrchestrate({
          scope_type: "report",
          scope_id: id!,
          concurrency,
        });
      }
      const { data, error } = await invokeFunction("agent-orchestrate", {
        scope_type: "report",
        scope_id: id,
        concurrency,
      });
      if (error) throw error;
      return data;
    },
    onSuccess: (d: any) => {
      const shortId = d?.run_id ? String(d.run_id).slice(0, 8) : "—";
      toast.success(`Run: ${shortId} is in progress`);
      qc.invalidateQueries({ queryKey: ["active-execution-locks"] });
      qc.invalidateQueries({ queryKey: ["runs-report", id] });
      qc.invalidateQueries({ queryKey: ["scenario-results"] });
      qc.invalidateQueries({ queryKey: ["tests-overview"] });
      setTab("runs");
    },
    onError: (e: any) => toast.error(orchestrateStartErrorMessage(e)),
  });

  if (!report) return <AppLayout><div className="p-8">Loading…</div></AppLayout>;

  return (
    <AppLayout>
      <div className="p-8 space-y-6">
        <ReportHeader report={report} />
        <div className="space-y-2">
          <Textarea
            value={genContext}
            onChange={(e) => setGenContext(e.target.value)}
            placeholder="Optional context for scenario generation (e.g. focus areas, business rules, known edge cases)…"
            className="min-h-[80px] text-sm"
          />
          <div className="flex gap-2">
            <TooltipProvider>
              <Tooltip>
                <TooltipTrigger asChild>
                  <span tabIndex={0}>
                    <Button
                      variant="outline"
                      onClick={() => genScenarios.mutate()}
                      disabled={genScenarios.isPending || !genContext.trim()}
                    >
                      <Sparkles className="h-4 w-4 mr-1" /> {genScenarios.isPending ? "Generating…" : "Generate scenarios"}
                    </Button>
                  </span>
                </TooltipTrigger>
                {!genContext.trim() && (
                  <TooltipContent>Add context above to generate scenarios</TooltipContent>
                )}
              </Tooltip>
            </TooltipProvider>
            <ConcurrencySelect
              unit="scenarios"
              value={concurrency}
              onChange={setConcurrency}
              disabled={runSuite.isPending || executionLocks.isReportRunning(id!, report.workstream_id)}
            />
            <Button
              onClick={() => runSuite.mutate()}
              disabled={runSuite.isPending || executionLocks.isReportRunning(id!, report.workstream_id)}
            >
              {runSuite.isPending || executionLocks.isReportRunning(id!, report.workstream_id)
                ? <><Loader2 className="h-4 w-4 mr-1 animate-spin" /> Running suite…</>
                : <><Play className="h-4 w-4 mr-1" /> Run suite</>}
            </Button>
          </div>
        </div>


        <Tabs value={tab === "prerun" || tab === "history" ? "scenarios" : tab} onValueChange={setTab}>
          <TabsList>
            <TabsTrigger value="scenarios">Scenarios</TabsTrigger>
            <TabsTrigger value="runs">Runs</TabsTrigger>
          </TabsList>

          <TabsContent value="scenarios" className="space-y-2 mt-4">
            <NewScenarioForm reportId={id!} />
            {(scenarios || []).map((s: any) => (
              <ScenarioRow key={s.id} s={s} reportId={id!} agentsBlocked={rtb} />
            ))}
            {!scenarios?.length && <div className="text-sm text-muted-foreground">No scenarios yet.</div>}
          </TabsContent>

          <TabsContent value="runs" className="space-y-2 mt-4">
            {(runs || []).map((r) => (
              <div key={r.id} className="flex items-center justify-between border border-border rounded-md p-3 hover:bg-secondary/40 gap-2">
                <Link to={`/runs/${r.id}`} className="flex items-center justify-between flex-1 min-w-0 gap-3">
                  <span className="mono text-xs">{r.id.slice(0, 8)}</span>
                  <span className="text-[10px] uppercase mono px-1.5 py-0.5 rounded bg-secondary text-muted-foreground">
                    {r.scope_type === "workstream" ? "report" : "screen"}
                  </span>
                  <span className="text-xs">{(r.summary as any)?.pass ?? 0}✓ / {(r.summary as any)?.fail ?? 0}✗</span>
                  <span className="text-xs text-muted-foreground">{new Date(r.started_at!).toLocaleString()}</span>
                  <StatusChip status={r.status} />
                </Link>
                {r.status !== "running" && (
                  <Button
                    size="sm"
                    variant="ghost"
                    className="text-destructive hover:text-destructive shrink-0"
                    onClick={async () => {
                      if (!confirm(`Delete run ${r.id.slice(0, 8)} and all its results?`)) return;
                      try {
                        if (rtb) {
                          await deleteRunApi(r.id);
                        } else {
                          const { error } = await supabase.from("runs").delete().eq("id", r.id);
                          if (error) throw error;
                        }
                        toast.success("Run deleted");
                        qc.invalidateQueries({ queryKey: ["runs-report", id] });
                        qc.invalidateQueries({ queryKey: ["all-runs"] });
                        qc.invalidateQueries({ queryKey: ["scenario-results"] });
                      } catch (e: any) {
                        toast.error(e instanceof ApiError ? e.code : e?.message || "Delete failed");
                      }
                    }}
                  >
                    <Trash2 className="h-3 w-3" />
                  </Button>
                )}
              </div>
            ))}
            {!runs?.length && <div className="text-sm text-muted-foreground">No runs yet.</div>}
          </TabsContent>
        </Tabs>
      </div>
    </AppLayout>
  );
}

function ReportHeader({ report }: { report: any }) {
  const qc = useQueryClient();
  const navigate = useNavigate();
  const rtb = isRtbAuth();
  const [edit, setEdit] = useState(false);
  const [duping, setDuping] = useState(false);
  const { data: tree } = useQuery({
    queryKey: ["report-tree", rtb],
    queryFn: async () => {
      if (rtb) {
        const t = await fetchScreensTree({ limit: 2000 });
        return { ws: t.workstreams, rep: t.screens };
      }
      const ws = (await supabase.from("workstreams").select("*").order("name")).data ?? [];
      const rep = (await supabase.from("reports").select("*").order("name")).data ?? [];
      return { ws, rep };
    },
  });
  const del = async () => {
    try {
      let msg = deleteReportConfirm(report.name);
      if (rtb) {
        const prev = await previewDeleteScreen(report.id);
        msg = `${msg}\n\nWill remove: ${formatDeleteCounts(prev.counts)}`;
      }
      if (!confirm(msg)) return;
      if (rtb) await deleteScreenApi(report.id);
      else await deleteReport(report.id);
      toast.success("Screen deleted");
      navigate("/reports");
    } catch (e: any) {
      toast.error(e instanceof ApiError ? e.code : e?.message || "Delete failed");
    }
  };
  const dup = async () => {
    setDuping(true);
    try {
      const copy = rtb ? await duplicateScreenApi(report.id) : await duplicateReport(report.id);
      toast.success(`Duplicated screen as "${copy.name}"`);
      qc.invalidateQueries({ queryKey: ["report-tree"] });
      qc.invalidateQueries({ queryKey: ["report-status-map"] });
      navigate(`/reports/${copy.id}`);
    } catch (e: any) {
      toast.error(e instanceof ApiError ? e.code : e?.message || "Duplicate failed");
    } finally {
      setDuping(false);
    }
  };
  return (
    <div className="flex items-start justify-between">
      <div className="space-y-1 flex-1">
        <div className="text-xs text-muted-foreground mono">{report.workstreams?.name}</div>
        <h1 className="text-2xl font-semibold">{report.name}</h1>
        <a href={report.url} target="_blank" className="text-xs text-accent mono break-all">{report.url}</a>
        {report.reference_url && <div className="text-xs text-muted-foreground mono">ref: {report.reference_url}</div>}
      </div>
      <div className="flex flex-wrap gap-1 items-center justify-end">
        <Button size="sm" variant="outline" onClick={() => setEdit(true)}><Pencil className="h-3 w-3 mr-1" /> Edit Screen Details</Button>
        <Button size="sm" variant="outline" onClick={dup} disabled={duping} title="Duplicate this screen, test cases, saved scripts, mappings, and filter combinations">
          {duping ? <Loader2 className="h-3 w-3 mr-1 animate-spin" /> : <Copy className="h-3 w-3 mr-1" />}
          Duplicate
        </Button>
        <Button size="sm" variant="outline" onClick={del} className="text-destructive hover:text-destructive" title="Delete screen and its test cases, scripts, mappings, and results"><Trash2 className="h-3 w-3 mr-1" /> Delete</Button>
      </div>
      <ReportDialog tree={tree} report={report} open={edit} onOpenChange={setEdit} />
    </div>
  );
}

function NewScenarioForm({ reportId }: { reportId: string }) {
  const qc = useQueryClient();
  const [title, setTitle] = useState("");
  const [type, setType] = useState("warehouse_match");
  const [crit, setCrit] = useState("medium");
  const add = async () => {
    if (!title) return;
    try {
      if (isRtbAuth()) {
        await createScenario(reportId, { title, type, criticality: crit });
      } else {
        await supabase.from("scenarios").insert({ report_id: reportId, title, type, criticality: crit });
      }
      setTitle("");
      qc.invalidateQueries({ queryKey: ["scenarios", reportId] });
    } catch (e: any) {
      toast.error(e instanceof ApiError ? e.code : e?.message || "Create failed");
    }
  };
  return (
    <div className="flex gap-2 items-center border border-dashed border-border rounded-md p-2">
      <Input className="flex-1" placeholder="New scenario title" value={title} onChange={(e) => setTitle(e.target.value)} />
      <Select value={type} onValueChange={setType}>
        <SelectTrigger className="w-44"><SelectValue /></SelectTrigger>
        <SelectContent>
          {["warehouse_match", "reference_match", "trend", "range_check", "functional_check"].map((t) => <SelectItem key={t} value={t}>{t}</SelectItem>)}
        </SelectContent>
      </Select>
      <Select value={crit} onValueChange={setCrit}>
        <SelectTrigger className="w-32"><SelectValue /></SelectTrigger>
        <SelectContent>{CRIT.map((c) => <SelectItem key={c} value={c}>{c}</SelectItem>)}</SelectContent>
      </Select>
      <Button size="sm" onClick={add}><Plus className="h-3 w-3 mr-1" /> Add</Button>
    </div>
  );
}

function ScenarioRow({ s, reportId, agentsBlocked: _agentsBlocked }: { s: any; reportId: string; agentsBlocked?: boolean }) {
  const qc = useQueryClient();
  const rtb = isRtbAuth();
  const [duping, setDuping] = useState(false);
  const update = async (patch: any) => {
    try {
      if (rtb) await patchScenario(reportId, s.id, patch);
      else await supabase.from("scenarios").update(patch).eq("id", s.id);
      qc.invalidateQueries({ queryKey: ["scenarios", reportId] });
    } catch (e: any) {
      toast.error(e instanceof ApiError ? e.code : e?.message || "Update failed");
    }
  };
  const del = async () => {
    try {
      let msg = deleteScenarioConfirm(s.title);
      if (rtb) {
        const prev = await previewDeleteScenario(reportId, s.id);
        msg = `${msg}\n\nWill remove: ${formatDeleteCounts(prev.counts)}`;
      }
      if (!confirm(msg)) return;
      if (rtb) await deleteScenarioApi(reportId, s.id);
      else await deleteScenario(s.id);
      toast.success("Test case deleted");
      qc.invalidateQueries({ queryKey: ["scenarios", reportId] });
    } catch (e: any) {
      toast.error(e instanceof ApiError ? e.code : e?.message || "Delete failed");
    }
  };
  const dup = async () => {
    setDuping(true);
    try {
      const copy = rtb ? await duplicateScenarioApi(reportId, s.id) : await duplicateScenario(s.id);
      toast.success(`Duplicated as "${copy.title}"`);
      qc.invalidateQueries({ queryKey: ["scenarios", reportId] });
    } catch (e: any) {
      toast.error(e instanceof ApiError ? e.code : e?.message || "Duplicate failed");
    } finally {
      setDuping(false);
    }
  };
  return (
    <Card className={s.deferred ? "opacity-60" : ""}>
      <CardContent className="pt-4 flex items-center gap-2">
        <Link to={`/scenarios/${s.id}`} className="flex-1 group">
          <div className="font-medium text-sm group-hover:text-accent flex items-center gap-1">
            {s.title} <ChevronRight className="h-3 w-3 opacity-50" />
          </div>
          <div className="text-[10px] text-muted-foreground mono mt-1">{s.type} · {s.criticality}{s.deferred && " · deferred"}</div>
        </Link>
        <Select value={s.criticality} onValueChange={(v) => update({ criticality: v })}>
          <SelectTrigger className="w-28 h-8"><SelectValue /></SelectTrigger>
          <SelectContent>{CRIT.map((c) => <SelectItem key={c} value={c}>{c}</SelectItem>)}</SelectContent>
        </Select>
        <Button size="sm" variant="ghost" onClick={() => update({ deferred: !s.deferred })}>{s.deferred ? "Restore" : "Defer"}</Button>
        <Button size="sm" variant="ghost" onClick={dup} disabled={duping} title="Duplicate this test case including its saved script, filter combinations, KPI settings, and SQL binding">
          {duping ? <Loader2 className="h-3 w-3 animate-spin" /> : <Copy className="h-3 w-3" />}
        </Button>
        <Button size="sm" variant="ghost" onClick={del} title="Delete this test case, its saved script, filter combinations, and version history"><Trash2 className="h-3 w-3" /></Button>
      </CardContent>
    </Card>
  );
}

