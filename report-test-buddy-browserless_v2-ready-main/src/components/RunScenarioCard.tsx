import { useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { supabase } from "@/integrations/supabase/client";
import { isRtbAuth } from "@/lib/authMode";
import {
  deferScenario,
  fetchTestsStatusHistory,
  saveTestResultAnalysis,
} from "@/api/testsStatus";
import { ApiError } from "@/api/client";
import { ResultScreenshotLink } from "@/lib/resultScreenshot";
import { invokeFunction } from "@/lib/functions";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import { StatusChip } from "@/components/StatusChip";
import { Dialog, DialogContent, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { ChevronDown, ChevronRight, Wrench, Pencil, Clock, Save, History } from "lucide-react";
import { toast } from "sonner";
import { StoredResultTable } from "@/components/StoredResultTable";
import { fetchCanonicalScript } from "@/lib/canonicalScript";
import { configuredKpiNames, deriveStoredResultStatus } from "@/lib/kpi-values";
import {
  aggregateComboExecutionAudits,
  formatExtractionStatusLabel,
  resolveValidationDisplayStatus,
} from "@/lib/extraction-status-label";

type TR = {
  id: string;
  scenario_id: string;
  run_id: string;
  status: string;
  criticality?: string | null;
  severity?: string | null;
  analysis?: string | null;
  expected?: any;
  actual?: any;
  diff?: any;
  healing_status?: string | null;
  healing_proposal?: any;
  screenshot_url?: string | null;
  created_at: string;
};

const NOT_MIGRATED = "Not migrated yet";

type Props = {
  scenarioId: string;
  scenarioTitle: string;
  scenarioType: string; // warehouse_match | reference_match | trend | range_check | functional
  scenarioMeta?: string;
  /** From RunDetail's shared script query — avoids a second GET /scenarios/:id/script.
   * `undefined` = still loading; `null` = loaded with no script/spec for this scenario. */
  assertionSpec?: any | null;
  results: TR[]; // one per combo, may be length 1
  defaultOpen?: boolean;
  onChanged?: () => void;
};

const overallFromStatuses = (statuses: Array<"pass" | "fail" | "pending">): "pass" | "fail" | "pending" => {
  if (!statuses.length) return "pending";
  if (statuses.some((s) => s === "fail")) return "fail";
  if (statuses.some((s) => s === "pending")) return "pending";
  return "pass";
};

const badge = (s: "pass" | "fail" | "pending") => {
  const cls =
    s === "pass"
      ? "bg-emerald-500/15 text-emerald-600 dark:text-emerald-400 border-emerald-500/30"
      : s === "fail"
      ? "bg-destructive/15 text-destructive border-destructive/30"
      : "bg-secondary text-muted-foreground border-border";
  return (
    <span className={`mono uppercase text-[10px] px-1.5 py-0.5 rounded border ${cls}`}>
      {s}
    </span>
  );
};

export function RunScenarioCard({
  scenarioId,
  scenarioTitle,
  scenarioType,
  scenarioMeta,
  assertionSpec,
  results,
  defaultOpen,
  onChanged,
}: Props) {
  const rtb = isRtbAuth();
  const [open, setOpen] = useState(!!defaultOpen);
  const latest = results[0];
  const spec = assertionSpec;
  const resultsWithDerived = useMemo(() =>
    (results || []).map((r) => {
      // Spec still loading (undefined) or absent after fetch (null): keep
      // parent/stored status. Deriving with no assertion_spec compares every
      // extracted alias and falsely marks completed cases fail until reload.
      if (spec === undefined || spec === null) {
        const stored =
          r.derivedStatus === "pass" || r.derivedStatus === "fail" || r.derivedStatus === "pending"
            ? r.derivedStatus
            : r.status === "pass" || r.status === "fail" || r.status === "pending"
              ? r.status
              : "pending";
        return { ...r, derivedStatus: stored };
      }
      return {
        ...r,
        // Recalculate with this scenario's saved assertion spec so the summary
        // badge and expanded KPI table cannot disagree.
        derivedStatus: deriveStoredResultStatus({
          actual: r.actual,
          expected: r.expected,
          spec,
          scenarioType,
          diff: r.diff,
          fallbackStatus: r.status,
        }),
      };
    }),
  [results, spec, scenarioType]);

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
        // Keep today's Run-detail behaviour: deferred flag only (no note_memory).
        await deferScenario(scenarioId, false);
      } else {
        await supabase.from("scenarios").update({ deferred: true }).eq("id", scenarioId);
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
        // Keep today's Run-detail behaviour: analysis only (no operator_notes).
        await saveTestResultAnalysis(trId, body, false);
      } else {
        await supabase.from("test_results").update({ analysis: body }).eq("id", trId);
      }
      toast.success("RCA updated");
      onChanged?.();
    } catch (e: unknown) {
      toast.error(e instanceof ApiError ? e.code : (e as Error)?.message || "Save failed");
    }
  };

  const overallStatus = overallFromStatuses(resultsWithDerived.map((r: any) => r.derivedStatus));
  const latestDerivedStatus = resultsWithDerived[0]?.derivedStatus || "pending";
  const showLatestFailureDetails = latestDerivedStatus !== "pass";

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
        {(latest?.criticality || latest?.severity) && (
          <StatusChip status={(latest.criticality || latest.severity) as string} />
        )}
        <div className="flex-1 min-w-0">
          <Link
            to={`/scenarios/${scenarioId}`}
            className="text-sm font-medium hover:text-accent block truncate"
          >
            {scenarioTitle}
          </Link>
          {scenarioMeta && (
            <div className="text-xs text-muted-foreground mono truncate">{scenarioMeta}</div>
          )}
        </div>
        <div className="text-xs text-muted-foreground whitespace-nowrap">
          {resultsWithDerived.length} combo{resultsWithDerived.length === 1 ? "" : "s"}
        </div>
        <div className="text-xs text-muted-foreground mono whitespace-nowrap">
          {latest?.created_at ? new Date(latest.created_at).toLocaleString() : "—"}
        </div>
      </div>

      {open && (
        <div className="border-t border-border bg-secondary/20 p-3 space-y-3 text-xs">
          <ScenarioResultTable results={resultsWithDerived} scenarioType={scenarioType} spec={spec} />
          <ScenarioKpiTolerancesReadOnly
            scenarioId={scenarioId}
            scenarioType={scenarioType}
            assertionSpec={assertionSpec}
            results={results}
          />

          {(() => {
            // Footer must reflect ALL combos on this card. Using results[0] alone
            // showed Extraction/Validation PASS when combo A passed and combo B failed.
            const aggregated = aggregateComboExecutionAudits(
              resultsWithDerived.map((r: any) =>
                (r?.actual && typeof r.actual === "object" && r.actual.execution) ||
                (r?.diff && typeof r.diff === "object" && r.diff.__execution) ||
                null,
              ),
            );
            if (!aggregated) return null;
            const category = aggregated.category;
            const missing = aggregated.missing_fields;
            if (!category && !missing.length) return null;
            const extractionLabel = formatExtractionStatusLabel(category);
            // Validation follows overall scenario outcome (any combo fail → FAIL).
            const validationLabel = resolveValidationDisplayStatus(category, overallStatus);
            const validationChipStatus =
              validationLabel === "PASS" ? "pass" : validationLabel === "PENDING" ? "pending" : "fail";
            return (
              <div className="mono text-[11px] text-muted-foreground space-y-0.5">
                {category && (
                  <div>
                    Extraction Status:{" "}
                    <StatusChip status={category} label={extractionLabel} />
                  </div>
                )}
                {category && (
                  <div>
                    Validation Status:{" "}
                    <StatusChip status={validationChipStatus} label={validationLabel} />
                  </div>
                )}
                {missing.length > 0 && (
                  <div>Missing fields: {missing.join(", ")}</div>
                )}
              </div>
            );
          })()}
          {latest?.analysis && (
            <div>
              <span className="text-muted-foreground mono">RCA: </span>
              <span>{latest.analysis}</span>
            </div>
          )}
          {!rtb && latest?.healing_proposal && showLatestFailureDetails && (
            <div className="border border-border rounded-md p-2 bg-background/40">
              <div className="text-muted-foreground mono mb-1">
                Proposed fix · status: {latest.healing_status || "proposed"}
              </div>
              {latest.healing_proposal.rationale && <div>{latest.healing_proposal.rationale}</div>}
              {latest.healing_proposal.patched_playwright_code && (
                <pre className="mono text-[10px] mt-1 whitespace-pre-wrap">
                  {latest.healing_proposal.patched_playwright_code}
                </pre>
              )}
            </div>
          )}
          <ResultScreenshotLink result={latest} />
          {latest && showLatestFailureDetails && (
            <RcaEditor
              trId={latest.id}
              initial={latest.analysis || ""}
              onSave={saveRca}
            />
          )}
          <div className="flex flex-wrap gap-2 pt-2 border-t border-border">
            {!rtb && latest && showLatestFailureDetails && (
              <Button
                size="sm"
                variant="outline"
                disabled={proposingId === latest.id}
                onClick={() => proposeFix(latest.id)}
              >
                <Wrench className="h-3 w-3 mr-1" />
                {proposingId === latest.id ? "Proposing…" : "Propose fix"}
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
            <HistoryToggle scenarioId={scenarioId} currentRunId={latest?.run_id} rtb={rtb} />
          </div>
        </div>
      )}
    </div>
  );
}

function ScenarioResultTable({
  results,
  scenarioType,
  spec,
}: {
  results: Array<TR & { derivedStatus?: "pass" | "fail" | "pending" }>;
  scenarioType: string;
  spec?: any;
}) {
  const [openCombo, setOpenCombo] = useState<{ label: string; filters: any } | null>(null);

  if (!results.length) {
    return <div className="text-muted-foreground">No execution recorded.</div>;
  }

  const errorBanners = results.flatMap((tr, idx) => {
    const comboLabel = (tr.actual?.filter || tr.expected?.filter || `Filter #${idx + 1}`) as string;
    const actualErr =
      (tr.actual && typeof tr.actual === "object" && (tr.actual.error || tr.actual.message)) || null;
    const expectedErr =
      (tr.expected && typeof tr.expected === "object" &&
        tr.expected.error && tr.expected.error !== "script_generation_failed" &&
        (tr.expected.error || tr.expected.message)) || null;
    if (!actualErr && !expectedErr) return [];
    const kind =
      tr.expected?.error === "script_generation_failed"
        ? "Script generation failed"
        : tr.expected?.source === "scrape"
        ? "Scrape failed"
        : "Execution error";
    return [{ comboLabel, kind, message: String(actualErr || expectedErr || "Unknown error") }];
  });

  return (
    <div className="space-y-3">
      <div className="flex items-center gap-2 text-xs">
        <span className="text-muted-foreground">Overall Status:</span>
        {badge(overallFromStatuses(results.map((r: any) => r.derivedStatus || r.status || "pending")))}
        <span className="text-muted-foreground ml-2">Type:</span>
        <span className="mono">{scenarioType}</span>
      </div>

      {errorBanners.length > 0 && (
        <div className="space-y-2">
          {errorBanners.map((b, i) => (
            <div
              key={i}
              className="border border-destructive/40 bg-destructive/10 text-destructive rounded-md p-2 text-xs"
            >
              <div className="font-semibold mono">
                {b.comboLabel} · {b.kind}
              </div>
              <div className="mt-1 whitespace-pre-wrap break-words">{b.message}</div>
            </div>
          ))}
        </div>
      )}

      <div className="space-y-3">
        {results.map((tr, idx) => {
          const filters = tr.actual?.filters_applied || null;
          const fromApplied = filters && typeof filters === "object"
            ? Object.entries(filters)
                .filter(([key]) => key && !String(key).startsWith("__"))
                .map(([, value]) => {
                  if (value == null) return "";
                  if (typeof value === "object") {
                    return String((value as any).option ?? (value as any).verified ?? (value as any).value ?? "").trim();
                  }
                  return String(value).trim();
                })
                .filter(Boolean)
                .join(" / ")
            : "";
          const rawLabel = String(tr.actual?.filter || tr.expected?.filter || fromApplied || `Filter #${idx + 1}`);
          const comboLabel = /^combo[_ ]?\d+$/i.test(rawLabel) && fromApplied ? fromApplied : rawLabel;
          const hasFilters = filters && typeof filters === "object" && Object.keys(filters).length > 0;
          return (
            <div key={tr.id || idx} className="border border-border rounded-md overflow-hidden bg-background/40">
              <div className="flex items-center gap-2 px-2 py-1 bg-secondary/40 border-b border-border text-xs">
                {hasFilters ? (
                  <button
                    className="text-accent hover:underline font-semibold text-left"
                    onClick={() => setOpenCombo({ label: comboLabel, filters })}
                  >
                    {comboLabel}
                  </button>
                ) : (
                  <span className="font-semibold">{comboLabel}</span>
                )}
                <span className="ml-auto">{badge((tr.derivedStatus as any) || (tr.status as any) || "pending")}</span>
              </div>
              <div className="p-2">
                <StoredResultTable
                  actual={tr.actual}
                  expected={tr.expected}
                  spec={spec}
                  scenarioType={scenarioType}
                  status={tr.derivedStatus || tr.status}
                  diff={tr.diff}
                />
              </div>
            </div>
          );
        })}
      </div>

      <Dialog open={!!openCombo} onOpenChange={(o) => !o && setOpenCombo(null)}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{openCombo?.label}</DialogTitle>
          </DialogHeader>
          <div className="space-y-2 text-xs">
            {openCombo &&
              Object.entries(openCombo.filters || {}).map(([k, v]: any) => (
                <div key={k} className="flex items-start gap-2 border-b border-border pb-1">
                  <div className="font-semibold w-40 mono">{k}</div>
                  <div className="mono text-muted-foreground flex-1">
                    {typeof v === "object" ? v?.option ?? JSON.stringify(v) : String(v)}
                  </div>
                </div>
              ))}
            {openCombo && !Object.keys(openCombo.filters || {}).length && (
              <div className="text-muted-foreground">No filter values defined.</div>
            )}
          </div>
        </DialogContent>
      </Dialog>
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
        (
          await supabase
            .from("test_results")
            .select("id, run_id, status, criticality, severity, analysis, created_at")
            .eq("scenario_id", scenarioId)
            .order("created_at", { ascending: false })
            .limit(50)
        ).data ?? []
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
              className={`flex items-center gap-3 px-3 py-2 text-xs hover:bg-secondary/40 ${
                h.run_id === currentRunId ? "bg-accent/5" : ""
              }`}
            >
              <StatusChip status={h.status} />
              {(h.criticality || h.severity) && (
                <StatusChip status={h.criticality || h.severity} />
              )}
              <span className="mono text-muted-foreground">
                {new Date(h.created_at).toLocaleString()}
              </span>
              <span className="flex-1 min-w-0 truncate">
                {h.analysis || (h.has_analysis ? "Analysis available" : "—")}
              </span>
              <span className="mono text-muted-foreground">run {h.run_id?.slice(0, 8)}</span>
            </Link>
          ))}
          {!data?.length && (
            <div className="px-3 py-2 text-xs text-muted-foreground">No history.</div>
          )}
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

function ScenarioKpiTolerancesReadOnly({
  scenarioId,
  scenarioType,
  assertionSpec,
  results,
}: {
  scenarioId: string;
  scenarioType: string;
  assertionSpec?: any;
  results?: any[];
}) {
  const rtb = isRtbAuth();
  // Prefer assertionSpec from RunDetail's shared fetch (RTB). Supabase fallback
  // only when that prop was not provided.
  const { data: script } = useQuery({
    queryKey: ["scenario-tolerances", scenarioId],
    enabled: !rtb && assertionSpec == null,
    queryFn: async () =>
      (await fetchCanonicalScript(scenarioId, "assertion_spec")).data,
  });
  // Preserve the run-time tolerance values, but only for KPIs that remain in
  // the current case configuration. Removed KPIs must not reappear from an old
  // run snapshot or a stale React Query cache entry.
  const snapshot = (() => {
    if (!results || !results.length) return null;
    for (const r of results) {
      const snap = r?.actual?.tolerances_snapshot;
      if (snap && typeof snap === "object" && Object.keys(snap).length) return snap as Record<string, any>;
    }
    return null;
  })();
  const liveSpec =
    (assertionSpec && typeof assertionSpec === "object" && Object.keys(assertionSpec).length
      ? assertionSpec
      : null) ||
    (script as any)?.assertion_spec ||
    {};
  const liveToleranceKpis =
    liveSpec.kpi_tolerances && typeof liveSpec.kpi_tolerances === "object"
      ? Object.keys(liveSpec.kpi_tolerances)
      : [];
  const liveKpis = liveToleranceKpis.length
    ? liveToleranceKpis
    : configuredKpiNames(liveSpec);
  const rawTol = snapshot || (liveSpec.kpi_tolerances || {});
  const tol = liveKpis.length
    ? Object.fromEntries(Object.entries(rawTol).filter(([label]) => liveKpis.includes(label)))
    : rawTol;
  const entries = Object.entries(tol);
  const opLabel = (op?: string) =>
    op === "lte" ? "actual ≤ reference"
    : op === "gte" ? "actual ≥ reference"
    : op === "gt" ? "actual > reference"
    : op === "lt" ? "actual < reference"
    : "actual = reference";

  const isRefMatch = scenarioType === "reference_match";
  const isValidOp = (o: any): o is string =>
    o === "eq" || o === "lte" || o === "gte" || o === "gt" || o === "lt";
  let globalOp: string | undefined;
  if (isRefMatch) {
    // Match ScenarioDetail: assertion_spec.compare_op wins, then shared per-KPI op.
    if (isValidOp(liveSpec.compare_op)) {
      globalOp = liveSpec.compare_op;
    } else {
      const ops = entries
        .map(([, v]: any) => (typeof v === "object" ? v?.op : undefined))
        .filter(isValidOp);
      globalOp = ops.length ? (ops.every((o) => o === ops[0]) ? ops[0] : undefined) : "eq";
    }
  }

  return (
    <div className="border border-border rounded-md p-3 bg-background/40">
      <div className="flex items-center justify-between mb-2 gap-2">
        <div>
          <div className="text-xs font-semibold">KPI Tolerances</div>
          <div className="text-[10px] text-muted-foreground">Latest saved tolerances</div>
        </div>
        {isRefMatch && globalOp && (
          <div className="flex items-center gap-2 text-[11px]">
            <span className="text-muted-foreground">Shared condition:</span>
            <span className="mono font-semibold">{opLabel(globalOp)}</span>
          </div>
        )}
      </div>
      {!entries.length ? (
        <div className="text-[11px] text-muted-foreground">No KPI tolerances configured.</div>
      ) : (
        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-2">
          {entries.map(([k, v]: any) => {
            const val = typeof v === "object" && v ? v.value : v;
            const unit = (typeof v === "object" && v?.unit) || "pct";
            const op = typeof v === "object" ? v?.op : undefined;
            return (
              <div
                key={k}
                className="flex items-center justify-between gap-2 text-[11px] border border-border rounded px-2 py-1.5 bg-secondary/30"
              >
                <span className="mono truncate" title={k}>{k}</span>
                <span className="mono font-semibold whitespace-nowrap">
                  ±{val ?? 0}
                  {unit === "abs" ? "" : "%"}
                </span>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}
