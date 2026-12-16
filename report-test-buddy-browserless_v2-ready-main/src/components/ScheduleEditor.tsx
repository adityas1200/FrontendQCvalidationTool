import { useQuery, useQueryClient } from "@tanstack/react-query";
import { supabase } from "@/integrations/supabase/client";
import { invokeFunction } from "@/lib/functions";
import { isRtbAuth } from "@/lib/authMode";
import {
  createWorkstreamScheduleApi,
  deleteWorkstreamScheduleApi,
  fetchWorkstreamSchedules,
  patchWorkstreamScheduleApi,
} from "@/api/screens";
import { enqueueOrchestrate, orchestrateStartErrorMessage } from "@/api/orchestrate";
import { ApiError } from "@/api/client";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { toast } from "sonner";
import { Play, Plus, Trash2 } from "lucide-react";
import { useState } from "react";
import { readOrchestrateConcurrency } from "@/components/ConcurrencySelect";

const FREQ_PRESETS: Record<string, (h: number, m: number, dow: string) => string> = {
  hourly: (_h, m) => `${m} * * * *`,
  daily: (h, m) => `${m} ${h} * * *`,
  weekdays: (h, m) => `${m} ${h} * * 1-5`,
  weekly: (h, m, dow) => `${m} ${h} * * ${dow}`,
};

function cronToPreset(cron: string): { freq: string; hour: number; minute: number; dow: string } {
  const parts = cron.trim().split(/\s+/);
  if (parts.length !== 5) return { freq: "daily", hour: 7, minute: 0, dow: "1" };
  const [m, h, , , d] = parts;
  if (h === "*") return { freq: "hourly", hour: 0, minute: parseInt(m) || 0, dow: "1" };
  if (d === "1-5") return { freq: "weekdays", hour: parseInt(h) || 0, minute: parseInt(m) || 0, dow: "1" };
  if (d !== "*") return { freq: "weekly", hour: parseInt(h) || 0, minute: parseInt(m) || 0, dow: d };
  return { freq: "daily", hour: parseInt(h) || 0, minute: parseInt(m) || 0, dow: "1" };
}

const DAY_NAMES = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"];

function formatClock(hour: number, minute: number): string {
  const h24 = ((hour % 24) + 24) % 24;
  const m = ((minute % 60) + 60) % 60;
  const suffix = h24 >= 12 ? "PM" : "AM";
  const h12 = h24 % 12 || 12;
  return `${h12}:${String(m).padStart(2, "0")} ${suffix}`;
}

/** Friendly labels for common IANA zones (legacy Asia/Calcutta → India). */
const TZ_LABELS: Record<string, string> = {
  UTC: "UTC",
  "America/Los_Angeles": "Pacific Time (US)",
  "America/Denver": "Mountain Time (US)",
  "America/Chicago": "Central Time (US)",
  "America/New_York": "Eastern Time (US)",
  "Europe/London": "London (UK)",
  "Europe/Berlin": "Berlin (Central Europe)",
  "Europe/Paris": "Paris (Central Europe)",
  "Asia/Dubai": "Dubai (Gulf)",
  "Asia/Kolkata": "India Standard Time",
  "Asia/Calcutta": "India Standard Time",
  "Asia/Singapore": "Singapore",
  "Asia/Tokyo": "Tokyo (Japan)",
  "Australia/Sydney": "Sydney (Australia)",
};

function timezoneLabel(tz: string | null | undefined): string {
  const key = String(tz || "UTC").trim() || "UTC";
  if (TZ_LABELS[key]) return TZ_LABELS[key];
  // Fall back to city from IANA id: Asia/Kolkata → Kolkata
  const city = key.includes("/") ? key.split("/").pop()!.replace(/_/g, " ") : key;
  return city;
}

function describe(cron: string, timezone?: string | null): string {
  const p = cronToPreset(cron);
  const time = formatClock(p.hour, p.minute);
  const tz = timezone ? ` · ${timezoneLabel(timezone)}` : "";
  if (p.freq === "hourly") {
    const mm = String(p.minute).padStart(2, "0");
    return `Every hour at :${mm}${tz}`;
  }
  if (p.freq === "daily") return `Every day at ${time}${tz}`;
  if (p.freq === "weekdays") return `Every weekday (Mon–Fri) at ${time}${tz}`;
  if (p.freq === "weekly") {
    const day = DAY_NAMES[parseInt(p.dow, 10)] || "Monday";
    return `Every ${day} at ${time}${tz}`;
  }
  return cron;
}

/** Schedule a full report (workstream) — runs every screen under it. */
export function ReportScheduleEditor({
  workstreamId,
  reportName,
}: {
  workstreamId: string;
  reportName?: string;
}) {
  const rtb = isRtbAuth();
  return rtb
    ? <ReportScheduleEditorRtb workstreamId={workstreamId} reportName={reportName} />
    : <ReportScheduleEditorSb workstreamId={workstreamId} reportName={reportName} />;
}

function ReportScheduleEditorRtb({
  workstreamId,
  reportName,
}: {
  workstreamId: string;
  reportName?: string;
}) {
  const qc = useQueryClient();
  const { data, error, isError } = useQuery({
    queryKey: ["schedules-rtb-ws", workstreamId],
    queryFn: () => fetchWorkstreamSchedules(workstreamId),
  });

  const [freq, setFreq] = useState("daily");
  const [hour, setHour] = useState(7);
  const [minute, setMinute] = useState(0);
  const [dow, setDow] = useState("1");
  const browserTz = typeof Intl !== "undefined" ? Intl.DateTimeFormat().resolvedOptions().timeZone : "UTC";
  const [timezone, setTimezone] = useState<string>(browserTz || "UTC");

  const TZ_OPTIONS = Array.from(new Set([
    browserTz, "UTC",
    "America/Los_Angeles", "America/Denver", "America/Chicago", "America/New_York",
    "Europe/London", "Europe/Berlin", "Europe/Paris", "Asia/Dubai",
    "Asia/Kolkata", "Asia/Singapore", "Asia/Tokyo", "Australia/Sydney",
  ].filter(Boolean))) as string[];

  const cron = (FREQ_PRESETS[freq] || FREQ_PRESETS.daily)(hour, minute, dow);
  const schedules = data?.items ?? [];

  const toastAdminOrError = (e: any) => {
    if (e instanceof ApiError && (e.status === 403 || e.code === "admin_required" || e.code === "admin_only")) {
      toast.error("admin_required");
      return;
    }
    toast.error(e instanceof ApiError ? e.code : e?.message || "Request failed");
  };

  const save = async () => {
    try {
      await createWorkstreamScheduleApi(workstreamId, {
        cron,
        enabled: true,
        timezone,
      });
      toast.success(`Scheduled — ${describe(cron, timezone)}`);
      qc.invalidateQueries({ queryKey: ["schedules-rtb-ws", workstreamId] });
    } catch (e: any) {
      toastAdminOrError(e);
    }
  };

  const toggle = async (s: any) => {
    try {
      await patchWorkstreamScheduleApi(workstreamId, s.id, { enabled: !s.enabled });
      qc.invalidateQueries({ queryKey: ["schedules-rtb-ws", workstreamId] });
    } catch (e: any) {
      toastAdminOrError(e);
    }
  };
  const del = async (s: any) => {
    try {
      await deleteWorkstreamScheduleApi(workstreamId, s.id);
      qc.invalidateQueries({ queryKey: ["schedules-rtb-ws", workstreamId] });
    } catch (e: any) {
      toastAdminOrError(e);
    }
  };
  const updateTimezone = async (s: any, v: string) => {
    try {
      await patchWorkstreamScheduleApi(workstreamId, s.id, { timezone: v });
      qc.invalidateQueries({ queryKey: ["schedules-rtb-ws", workstreamId] });
    } catch (e: any) {
      toastAdminOrError(e);
    }
  };
  const runNow = async (s: any) => {
    try {
      await enqueueOrchestrate({
        scope_type: "workstream",
        scope_id: workstreamId,
        trigger_source: "schedule_manual",
        schedule_id: s.id,
        concurrency: readOrchestrateConcurrency(),
      });
      toast.success("Report run started");
      qc.invalidateQueries({ queryKey: ["active-execution-locks"] });
      qc.invalidateQueries({ queryKey: ["runs"] });
    } catch (e: any) {
      toast.error(orchestrateStartErrorMessage(e));
    }
  };

  if (isError) {
    if (error instanceof ApiError && (error.status === 403 || error.code === "admin_required" || error.code === "admin_only")) {
      return <div className="text-sm text-muted-foreground">Admin only</div>;
    }
    return <div className="text-sm text-destructive">{error instanceof ApiError ? error.code : (error as any)?.message || "Failed to load schedules"}</div>;
  }

  if (data?.admin_only) {
    return <div className="text-sm text-muted-foreground">Admin only</div>;
  }

  return (
    <ScheduleFormCard
      title={reportName ? `Schedule report · ${reportName}` : "Schedule this report"}
      subtitle="Runs every screen in this report on the cron below."
      freq={freq} setFreq={setFreq}
      hour={hour} setHour={setHour}
      minute={minute} setMinute={setMinute}
      dow={dow} setDow={setDow}
      timezone={timezone} setTimezone={setTimezone}
      tzOptions={TZ_OPTIONS}
      cron={cron}
      onSave={save}
      schedules={schedules}
      onToggle={toggle}
      onDelete={del}
      onUpdateTimezone={updateTimezone}
      onRunNow={runNow}
    />
  );
}

function ReportScheduleEditorSb({
  workstreamId,
  reportName,
}: {
  workstreamId: string;
  reportName?: string;
}) {
  const qc = useQueryClient();
  const { data: schedules } = useQuery({
    queryKey: ["schedules-ws", workstreamId],
    queryFn: async () =>
      (await supabase.from("schedules").select("*").eq("scope_type", "workstream").eq("scope_id", workstreamId).order("created_at", { ascending: false })).data ?? [],
  });

  const [freq, setFreq] = useState("daily");
  const [hour, setHour] = useState(7);
  const [minute, setMinute] = useState(0);
  const [dow, setDow] = useState("1");
  const browserTz = typeof Intl !== "undefined" ? Intl.DateTimeFormat().resolvedOptions().timeZone : "UTC";
  const [timezone, setTimezone] = useState<string>(browserTz || "UTC");

  const TZ_OPTIONS = Array.from(new Set([
    browserTz, "UTC",
    "America/Los_Angeles", "America/Denver", "America/Chicago", "America/New_York",
    "Europe/London", "Europe/Berlin", "Europe/Paris", "Asia/Dubai",
    "Asia/Kolkata", "Asia/Singapore", "Asia/Tokyo", "Australia/Sydney",
  ].filter(Boolean))) as string[];

  const cron = (FREQ_PRESETS[freq] || FREQ_PRESETS.daily)(hour, minute, dow);

  const save = async () => {
    const { error } = await supabase.from("schedules").insert({
      scope_type: "workstream",
      scope_id: workstreamId,
      cron,
      enabled: true,
      timezone,
    });
    if (error) return toast.error(error.message);
    toast.success(`Scheduled — ${describe(cron, timezone)}`);
    qc.invalidateQueries({ queryKey: ["schedules-ws", workstreamId] });
  };

  const toggle = async (s: any) => {
    await supabase.from("schedules").update({ enabled: !s.enabled }).eq("id", s.id);
    qc.invalidateQueries({ queryKey: ["schedules-ws", workstreamId] });
  };
  const del = async (s: any) => {
    await supabase.from("schedules").delete().eq("id", s.id);
    qc.invalidateQueries({ queryKey: ["schedules-ws", workstreamId] });
  };
  const updateTimezone = async (s: any, v: string) => {
    await supabase.from("schedules").update({ timezone: v }).eq("id", s.id);
    qc.invalidateQueries({ queryKey: ["schedules-ws", workstreamId] });
  };
  const runNow = async (s: any) => {
    try {
      await invokeFunction("agent-orchestrate", {
        scope_type: "workstream",
        scope_id: workstreamId,
        trigger_source: "schedule_manual",
        schedule_id: s.id,
        concurrency: readOrchestrateConcurrency(),
      });
      toast.success("Report run started");
    } catch (e: any) {
      toast.error(e?.message || "Failed to start run");
    }
  };

  return (
    <ScheduleFormCard
      title={reportName ? `Schedule report · ${reportName}` : "Schedule this report"}
      subtitle="Runs every screen in this report on the cron below."
      freq={freq} setFreq={setFreq}
      hour={hour} setHour={setHour}
      minute={minute} setMinute={setMinute}
      dow={dow} setDow={setDow}
      timezone={timezone} setTimezone={setTimezone}
      tzOptions={TZ_OPTIONS}
      cron={cron}
      onSave={save}
      schedules={schedules || []}
      onToggle={toggle}
      onDelete={del}
      onUpdateTimezone={updateTimezone}
      onRunNow={runNow}
    />
  );
}

function ScheduleFormCard(props: {
  title: string;
  subtitle?: string;
  freq: string; setFreq: (v: string) => void;
  hour: number; setHour: (v: number) => void;
  minute: number; setMinute: (v: number) => void;
  dow: string; setDow: (v: string) => void;
  timezone: string; setTimezone: (v: string) => void;
  tzOptions: string[];
  cron: string;
  onSave: () => void;
  schedules: any[];
  onToggle: (s: any) => void;
  onDelete: (s: any) => void;
  onUpdateTimezone: (s: any, v: string) => void;
  onRunNow: (s: any) => void;
}) {
  const {
    title, subtitle, freq, setFreq, hour, setHour, minute, setMinute, dow, setDow,
    timezone, setTimezone, tzOptions, cron, onSave,
    schedules, onToggle, onDelete, onUpdateTimezone, onRunNow,
  } = props;

  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-sm">{title}</CardTitle>
        {subtitle && <p className="text-xs text-muted-foreground font-normal">{subtitle}</p>}
      </CardHeader>
      <CardContent className="space-y-4">
        <div className="grid grid-cols-4 gap-2">
          <div>
            <div className="text-[10px] text-muted-foreground mb-1 uppercase">Frequency</div>
            <Select value={freq} onValueChange={setFreq}>
              <SelectTrigger><SelectValue /></SelectTrigger>
              <SelectContent>
                <SelectItem value="hourly">Hourly</SelectItem>
                <SelectItem value="daily">Daily</SelectItem>
                <SelectItem value="weekdays">Weekdays (Mon–Fri)</SelectItem>
                <SelectItem value="weekly">Weekly</SelectItem>
              </SelectContent>
            </Select>
          </div>
          {freq === "weekly" && (
            <div>
              <div className="text-[10px] text-muted-foreground mb-1 uppercase">Day</div>
              <Select value={dow} onValueChange={setDow}>
                <SelectTrigger><SelectValue /></SelectTrigger>
                <SelectContent>
                  {DAY_NAMES.map((d, i) => (
                    <SelectItem key={i} value={String(i)}>{d}</SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
          )}
          {freq !== "hourly" && (
            <div>
              <div className="text-[10px] text-muted-foreground mb-1 uppercase">Hour</div>
              <Select value={String(hour)} onValueChange={(v) => setHour(parseInt(v))}>
                <SelectTrigger><SelectValue /></SelectTrigger>
                <SelectContent className="max-h-60">
                  {Array.from({ length: 24 }, (_, i) => (
                    <SelectItem key={i} value={String(i)}>{formatClock(i, 0)}</SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
          )}
          <div>
            <div className="text-[10px] text-muted-foreground mb-1 uppercase">Minute</div>
            <Select value={String(minute)} onValueChange={(v) => setMinute(parseInt(v))}>
              <SelectTrigger><SelectValue /></SelectTrigger>
              <SelectContent className="max-h-60">
                {[0, 5, 10, 15, 20, 30, 45].map((m) => (
                  <SelectItem key={m} value={String(m)}>:{String(m).padStart(2, "0")}</SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>
        </div>
        <div className="flex items-end gap-2 bg-secondary/40 rounded p-3 flex-wrap">
          <div className="flex-1 min-w-[200px]">
            <div className="text-sm font-medium" title={`Technical: ${cron}`}>
              {describe(cron, timezone)}
            </div>
            <div className="text-[11px] text-muted-foreground mt-0.5">Preview — this is when the report will run</div>
          </div>
          <div>
            <div className="text-[10px] text-muted-foreground mb-1 uppercase">Timezone</div>
            <Select value={timezone} onValueChange={setTimezone}>
              <SelectTrigger className="w-56"><SelectValue /></SelectTrigger>
              <SelectContent className="max-h-60">
                {tzOptions.map((tz) => (
                  <SelectItem key={tz} value={tz}>{timezoneLabel(tz)}</SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>
          <Button onClick={onSave}><Plus className="h-3 w-3 mr-1" /> Add schedule</Button>
        </div>

        <div className="space-y-1">
          <div className="text-[10px] text-muted-foreground uppercase">Active schedules</div>
          {schedules.map((s: any) => (
            <div key={s.id} className={`flex items-center justify-between border border-border rounded p-2 text-sm gap-2 ${!s.enabled ? "opacity-50" : ""}`}>
              <div className="flex-1 min-w-0">
                <div className="truncate font-medium" title={`Technical: ${s.cron}`}>
                  {describe(s.cron, s.timezone || "UTC")}
                </div>
                {!s.enabled && (
                  <div className="text-[11px] text-muted-foreground">Paused</div>
                )}
              </div>
              <Select value={s.timezone || "UTC"} onValueChange={(v) => onUpdateTimezone(s, v)}>
                <SelectTrigger className="w-48 h-8 text-xs"><SelectValue /></SelectTrigger>
                <SelectContent className="max-h-60">
                  {tzOptions.map((tz) => (
                    <SelectItem key={tz} value={tz}>{timezoneLabel(tz)}</SelectItem>
                  ))}
                </SelectContent>
              </Select>
              <div className="flex gap-1">
                <Button size="sm" variant="ghost" onClick={() => void onRunNow(s)} title="Run now">
                  <Play className="h-3 w-3" />
                </Button>
                <Button size="sm" variant="ghost" onClick={() => onToggle(s)}>{s.enabled ? "Pause" : "Resume"}</Button>
                <Button size="sm" variant="ghost" onClick={() => onDelete(s)}><Trash2 className="h-3 w-3" /></Button>
              </div>
            </div>
          ))}
          {!schedules.length && <div className="text-xs text-muted-foreground">No schedules yet.</div>}
        </div>
      </CardContent>
    </Card>
  );
}
