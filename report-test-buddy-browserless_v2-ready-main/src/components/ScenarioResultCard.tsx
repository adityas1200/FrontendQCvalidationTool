import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { supabase } from "@/integrations/supabase/client";
import { isRtbAuth } from "@/lib/authMode";
import {
  deferScenario,
  fetchTestsStatusHistory,
  saveTestResultAnalysis,
} from "@/api/testsStatus";
import { ApiError } from "@/api/client";
import { enqueueOrchestrate, orchestrateStartErrorMessage } from "@/api/orchestrate";
import { invokeFunction } from "@/lib/functions";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import { StatusChip } from "@/components/StatusChip";
import { StoredResultTable } from "@/components/StoredResultTable";
import { deriveStoredResultStatus, storedRunLog, storedRunLogIsRca } from "@/lib/kpi-values";
import { labelFromFilterMap } from "@/lib/latestTestResults";
import { fetchCanonicalScript } from "@/lib/canonicalScript";
import { fetchCanonicalScriptApi } from "@/api/scenarios";
import { ChevronDown, ChevronRight, Wrench, Pencil, Clock, Save, History, Play } from "lucide-react";
import { toast } from "sonner";
import { useExecutionLocks } from "@/hooks/useExecutionLocks";

const NOT_MIGRATED = "Not migrated yet";

type Props = {
  scenarioId: string;
  scenarioTitle: string;
  scenarioMeta?: string; // e.g. "Workstream / Report · type · criticality"
  scenarioType?: string;
  reportId?: string | null;
  workstreamId?: string | null;
  result: any | null;
  /** Every row of the latest run — one per filter combination. */
  results?: any[] | null;
  /** Every CONFIGURED combination paired with its latest result, if one exists. */
  comboPairs?: { label: string; comboId?: string | null; result: any | null }[] | null;
  defaultOpen?: boolean;
  showRunLink?: boolean;
  rightSlot?: React.ReactNode;
  onChanged?: () => void;
};

export function ScenarioResultCard({
  scenarioId,
  scenarioTitle,
  scenarioMeta,
  scenarioType,
  reportId,
  workstreamId,
  result: l,
  results,
  comboPairs,
  defaultOpen = false,
  rightSlot,
  onChanged,
}: Props) {
  const rtb = isRtbAuth();
  const [open, setOpen] = useState(defaultOpen);
  const [runningComboId, setRunningComboId] = useState<string | null>(null);
  const queryClient = useQueryClient();
  const executionLocks = useExecutionLocks();
  const scenarioRunning = executionLocks.isScenarioRunning(
    scenarioId,
    reportId,
    workstreamId,
  );
  // The header must reflect EVERY filter combination of the latest run, not just
  // the newest row: one failing combo makes the scenario fail.
  const configuredPairs = comboPairs && comboPairs.length
    ? comboPairs
    : (results && results.length
        ? results.map((r: any, i: number) => ({
            label: r?.actual?.filter || r?.expected?.filter
              || labelFromFilterMap(r?.actual?.filters_applied) || `Filter #${i + 1}`,
            comboId: null,
            result: r,
          }))
        : (l ? [{
            label: l?.actual?.filter || l?.expected?.filter
              || labelFromFilterMap(l?.actual?.filters_applied) || "Filter #1",
            comboId: null,
            result: l,
          }] : []));
  const { data: scriptInfo, isLoading: scriptInfoLoading } = useQuery({
    queryKey: ["scenario-script-tolerance", scenarioId, rtb],
    enabled: !!scenarioId,
    queryFn: async () => {
      if (rtb) {
        const res = await fetchCanonicalScriptApi(scenarioId);
        return res.script;
      }
      return (await fetchCanonicalScript(scenarioId, "assertion_spec")).data;
    },
    staleTime: 0,
    refetchOnMount: "always",
  });
  const spec = (scriptInfo as any)?.assertion_spec;
  const pairsWithDerived = configuredPairs.map((p) => {
    const r = p.result;
    const derivedStatus = r
      ? deriveStoredResultStatus({
          actual: r.actual,
          expected: r.expected,
          spec,
          scenarioType,
          diff: r.diff,
          fallbackStatus: r.status,
        })
      : "pending";
    return { ...p, derivedStatus };
  });
  const issuePair =
    pairsWithDerived.find((p) => p.result?.analysis && p.derivedStatus === "fail")
    || pairsWithDerived.find((p) => p.derivedStatus === "fail")
    || pairsWithDerived.find((p) => p.derivedStatus === "pending")
    || pairsWithDerived.find((p) => p.result)
    || null;
  const issueResult = issuePair?.result || l;
  const issueStatus = issuePair?.derivedStatus || (issueResult ? deriveStoredResultStatus({ actual: issueResult.actual, expected: issueResult.expected, spec, scenarioType, diff: issueResult.diff, fallbackStatus: issueResult.status }) : "pending");
  const overallStatus = (() => {
    if (!pairsWithDerived.length) return "pending";
    const st = pairsWithDerived.map((p) => p.derivedStatus);
    if (st.some((x) => x === "fail")) return "fail";
    if (st.some((x) => x === "pending")) return "pending";
    return st.every((x) => x === "pass") ? "pass" : "pending";
  })();
  const runLog = storedRunLog(issueResult);
  const runLogIsRca = storedRunLogIsRca(issueResult);
  const latestDerivedStatus = l
    ? deriveStoredResultStatus({ actual: l.actual, expected: l.expected, spec, scenarioType, diff: l.diff, fallbackStatus: l.status })
    : "pending";

  const [proposingId, setProposingId] = useState<string | null>(null);

  /** Supabase-mode only — hidden in rtb (FEATURE_REMOVAL_PLAN). */
  const proposeFix = async (trId: string) => {
    if (rtb) return;
    toast.loading("Generating proposal…", { id: trId });
    setProposingId(trId);
    try {
      const { error } = await invokeFunction("agent-heal", { test_result_id: trId });
      if (error) throw error;
      toast.success("Healing proposal ready", { id: trId });
      onChanged?.();
    } catch (e: any) {
      toast.error(e.message || "Failed", { id: trId });
    } finally {
      setProposingId(null);
    }
  };

  const defer = async () => {
    try {
      if (rtb) {
        await deferScenario(scenarioId, true);
      } else {
        await supabase.from("scenarios").update({ deferred: true }).eq("id", scenarioId);
        await supabase.from("note_memory").insert({
          scenario_id: scenarioId,
          signature: "ignore_future",
          decision: "ignore_future",
          reason: "Deferred from results view",
          weight: 2,
        });
      }
      toast.success("Deferred — agent will skip in future runs");
      onChanged?.();
    } catch (e: unknown) {
      toast.error(e instanceof ApiError ? e.code : (e as Error)?.message || "Defer failed");
    }
  };

  const saveRca = async (trId: string, body: string) => {
    if (!body.trim()) return;
    try {
      if (rtb) {
        await saveTestResultAnalysis(trId, body, true);
      } else {
        await supabase.from("test_results").update({ analysis: body }).eq("id", trId);
        await supabase.from("operator_notes").insert({
          test_result_id: trId,
          scenario_id: scenarioId,
          note_type: "rca_update",
          body,
        });
      }
      toast.success("RCA updated");
      onChanged?.();
    } catch (e: unknown) {
      toast.error(e instanceof ApiError ? e.code : (e as Error)?.message || "Save failed");
    }
  };

  const runScenarioCombo = async (comboId?: string | null) => {
    const busyId = comboId || "__scenario__";
    setRunningComboId(busyId);
    const toastId = `scenario-run-${scenarioId}-${busyId}`;
    toast.loading(comboId ? "Running filter combination…" : "Running scenario…", { id: toastId });
    try {
      let data: { run_id?: string } | null = null;
      if (rtb) {
        data = await enqueueOrchestrate({
          scope_type: "scenario",
          scope_id: scenarioId,
          single_combo_id: comboId || null,
          trigger_source: "scenario_status_page",
          concurrency: 1,
        });
      } else {
        const res = await invokeFunction("agent-orchestrate", {
          scope_type: "scenario",
          scope_id: scenarioId,
          single_combo_id: comboId || null,
          trigger_source: "scenario_status_page",
          concurrency: 1,
        });
        if (res.error) throw res.error;
        data = res.data as { run_id?: string } | null;
      }
      toast.success(`Run ${String(data?.run_id || "").slice(0, 8) || "started"} is in progress`, { id: toastId });
      queryClient.invalidateQueries({ queryKey: ["active-execution-locks"] });
      onChanged?.();
    } catch (e: any) {
      toast.error(orchestrateStartErrorMessage(e), { id: toastId });
    } finally {
      setRunningComboId(null);
    }
  };

  return (
    <div className="border border-border rounded-md">
      <div className="flex items-center gap-3 p-3">
        <button
          onClick={() => setOpen(!open)}
          className="text-muted-foreground hover:text-foreground"
        >
          {open ? <ChevronDown className="h-4 w-4" /> : <ChevronRight className="h-4 w-4" />}
        </button>
        <StatusChip status={overallStatus} />
        {pairsWithDerived.length > 0 && (
          <span className="text-xs text-muted-foreground mono whitespace-nowrap" title="filter combinations in the latest result per combo">
            {pairsWithDerived.filter((p: any) => p.derivedStatus === "pass").length}/{pairsWithDerived.length} combo{pairsWithDerived.length === 1 ? "" : "s"}
          </span>
        )}
        {(l?.criticality || l?.severity) && <StatusChip status={l.criticality || l.severity} />}
        <div className="flex-1 min-w-0">
          <Link to={`/scenarios/${scenarioId}`} className="text-sm font-medium hover:text-accent block truncate">
            {scenarioTitle}
          </Link>
          {scenarioMeta && (
            <div className="text-xs text-muted-foreground mono truncate">{scenarioMeta}</div>
          )}
        </div>
        {issueResult && (issueStatus === "fail" || issueStatus === "pending") && runLog && (
          <div className="hidden md:block max-w-md text-xs text-destructive truncate" title={runLog}>
            {runLogIsRca ? "RCA: " : "Log: "}{runLog}
          </div>
        )}
        {l?.created_at && (
          <div className="text-xs text-muted-foreground mono whitespace-nowrap">
            {new Date(l.created_at).toLocaleString()}
          </div>
        )}
        <Button
          size="sm"
          variant="outline"
          disabled={runningComboId !== null || scenarioRunning}
          onClick={() => void runScenarioCombo(null)}
          title="Run every configured filter combination for this scenario"
        >
          <Play className="h-3 w-3 mr-1" />
          {scenarioRunning
            ? "Running…"
            : runningComboId === "__scenario__"
              ? "Starting…"
              : "Run"}
        </Button>
        {rightSlot}
      </div>
      {open && (
        <div className="border-t border-border bg-secondary/20 p-3 space-y-3 text-xs">
          {!l && <div className="text-muted-foreground">No execution recorded yet.</div>}
          {scriptInfoLoading && !rtb && (
            <div className="text-muted-foreground">Loading the Latest Result KPI configuration…</div>
          )}
          {(!scriptInfoLoading || rtb) && pairsWithDerived.length > 0 && (
            <>
              {issueResult && (issueStatus === "fail" || issueStatus === "pending") && runLog && (
                <div className="border border-destructive/30 bg-destructive/5 rounded p-2">
                  <span className="text-muted-foreground mono">{runLogIsRca ? "RCA: " : "Log: "}</span>
                  <span>{runLog}</span>
                </div>
              )}
              <div className="space-y-3">
                {pairsWithDerived.map((pair, i: number) => {
                  const r = pair.result;
                  return (
                  <div key={pair.comboId || r?.id || i} className="border border-border rounded-md">
                    <div className="flex items-center gap-2 px-2 py-1 bg-secondary/40 border-b border-border">
                      <StatusChip status={pair.derivedStatus || r?.status || "pending"} />
                      <span className="mono text-xs">
                        {pair.label || `combo ${i + 1}`}
                      </span>
                      <Button
                        size="sm"
                        variant="ghost"
                        className="ml-auto h-7"
                        disabled={!pair.comboId || runningComboId !== null || scenarioRunning}
                        onClick={() => void runScenarioCombo(pair.comboId)}
                        title={
                          pair.comboId
                            ? "Run this filter combination"
                            : "No configured combination id"
                        }
                      >
                        <Play className="h-3 w-3 mr-1" />
                        {runningComboId === pair.comboId ? "Starting…" : "Run"}
                      </Button>
                    </div>
                    <div className="p-2">
                      {r ? (
                        <div className="space-y-2">
                          {(pair.derivedStatus === "fail" || pair.derivedStatus === "pending") && storedRunLog(r) && (
                            <div className="border border-destructive/30 bg-destructive/5 rounded p-2">
                              <span className="text-muted-foreground mono">
                                {storedRunLogIsRca(r) ? "RCA: " : "Log: "}
                              </span>
                              <span>{storedRunLog(r)}</span>
                            </div>
                          )}
                          <StoredResultTable
                            actual={r.actual}
                            expected={r.expected}
                            spec={(scriptInfo as any)?.assertion_spec}
                            scenarioType={scenarioType}
                            status={pair.derivedStatus || r.status}
                            diff={r.diff}
                          />
                          {(pair.derivedStatus === "fail" || pair.derivedStatus === "pending") && (
                            <RcaEditor
                              trId={r.id}
                              initial={r.analysis || ""}
                              onSave={saveRca}
                            />
                          )}
                        </div>
                      ) : (
                        <div className="text-xs text-muted-foreground p-2">
                          This configured combination has no stored result yet. Select Run to execute it.
                        </div>
                      )}
                    </div>
                  </div>
                )})}
              </div>
              {!rtb && l && latestDerivedStatus !== "pass" && l.healing_proposal && (
                <div className="border border-border rounded-md p-2 bg-background/40">
                  <div className="text-muted-foreground mono mb-1">
                    Proposed fix · status: {l.healing_status || "proposed"}
                  </div>
                  {l.healing_proposal.rationale && <div>{l.healing_proposal.rationale}</div>}
                </div>
              )}
            </>
          )}
          <div className="flex flex-wrap gap-2 pt-2 border-t border-border">
            {!rtb && l && latestDerivedStatus !== "pass" && (
              <Button
                size="sm"
                variant="outline"
                disabled={proposingId === l.id}
                onClick={() => proposeFix(l.id)}
              >
                <Wrench className="h-3 w-3 mr-1" />
                {proposingId === l.id ? "Proposing…" : "Propose fix"}
              </Button>
            )}
            <Link to={`/scenarios/${scenarioId}`}>
              <Button size="sm" variant="outline">
                <Pencil className="h-3 w-3 mr-1" /> Update test scenario
              </Button>
            </Link>
            <Button size="sm" variant="outline" onClick={defer}>
              <Clock className="h-3 w-3 mr-1" /> Defer for future
            </Button>
            <HistoryToggle scenarioId={scenarioId} currentRunId={l?.run_id} rtb={rtb} />
          </div>
        </div>
      )}
    </div>
  );
}

function HistoryToggle({
  scenarioId,
  currentRunId,
  rtb,
}: {
  scenarioId: string;
  currentRunId?: string;
  rtb: boolean;
}) {
  const [show, setShow] = useState(false);
  const { data } = useQuery({
    queryKey: ["scenario-history", scenarioId, show, rtb],
    enabled: show,
    queryFn: async () => {
      if (rtb) {
        const res = await fetchTestsStatusHistory(scenarioId, { limit: 50 });
        return res.items;
      }
      return (
        (await supabase
          .from("test_results")
          .select("id, run_id, status, criticality, severity, analysis, actual, expected, created_at")
          .eq("scenario_id", scenarioId)
          .order("created_at", { ascending: false })
          .limit(50)).data ?? []
      );
    },
  });
  return (
    <div className="w-full">
      <Button size="sm" variant="ghost" onClick={() => setShow(!show)}>
        <History className="h-3 w-3 mr-1" /> {show ? "Hide history" : "View history"}
      </Button>
      {show && (
        <div className="mt-2 border border-border rounded-md divide-y divide-border">
          {(data || []).map((h: any) => (
            <Link
              key={h.id}
              to={`/runs/${h.run_id}`}
              className={`flex items-center gap-3 px-3 py-2 text-xs hover:bg-secondary/40 ${h.run_id === currentRunId ? "bg-accent/5" : ""}`}
            >
              <StatusChip status={h.status} />
              {(h.criticality || h.severity) && <StatusChip status={h.criticality || h.severity} />}
              <span className="mono text-muted-foreground">{new Date(h.created_at).toLocaleString()}</span>
              <span className="flex-1 min-w-0 truncate">
                {storedRunLog(h) || (h.has_analysis ? "Analysis available" : "—")}
              </span>
              <span className="mono text-muted-foreground">run {h.run_id?.slice(0, 8)}</span>
            </Link>
          ))}
          {!data?.length && <div className="px-3 py-2 text-xs text-muted-foreground">No history.</div>}
        </div>
      )}
    </div>
  );
}

function RcaEditor({
  trId,
  initial,
  onSave,
  disabled,
}: {
  trId: string;
  initial: string;
  onSave: (trId: string, body: string) => void | Promise<void>;
  disabled?: boolean;
}) {
  const [val, setVal] = useState(initial);
  return (
    <div className="flex gap-2 items-start pt-2 border-t border-border">
      <Textarea
        value={val}
        onChange={(e) => setVal(e.target.value)}
        placeholder="Update RCA / analysis…"
        className="min-h-[60px] flex-1 text-xs"
        disabled={disabled}
      />
      <Button
        size="sm"
        variant="outline"
        disabled={disabled}
        title={disabled ? NOT_MIGRATED : undefined}
        onClick={() => onSave(trId, val)}
      >
        <Save className="h-3 w-3 mr-1" /> Save RCA
      </Button>
    </div>
  );
}
