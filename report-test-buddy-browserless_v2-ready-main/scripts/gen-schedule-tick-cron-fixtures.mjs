/**
 * Golden fixtures for Python schedule-tick cron parity (R1 / #12a).
 * Uses the REAL npm cron-parser@4.9.0 — same as Deno schedule-tick
 * (supabase/functions/schedule-tick/index.ts L3, L38–41). No re-implementation.
 *
 * Run: node scripts/gen-schedule-tick-cron-fixtures.mjs
 * Writes: backend_py/tests/fixtures/schedule_tick_cron.json
 */
import { writeFileSync } from "node:fs";
import { resolve, dirname } from "node:path";
import { fileURLToPath } from "node:url";
import cronParser from "cron-parser";

const __dirname = dirname(fileURLToPath(import.meta.url));

/**
 * Mirror Deno schedule-tick evaluate:
 *   baseline = last_run_at ?? created_at
 *   tz = timezone || "UTC"
 *   parse with utc:true or tz
 *   prev = it.prev().toDate()
 *   due = prev > baseline
 */
function evaluate({ cron, timezone, now, last_run_at, created_at }) {
  const nowD = new Date(now);
  const baseline = new Date(last_run_at || created_at);
  const tz = timezone || "UTC";
  const it =
    tz === "UTC"
      ? cronParser.parseExpression(cron, { currentDate: nowD, utc: true })
      : cronParser.parseExpression(cron, { currentDate: nowD, tz });
  const prev = it.prev().toDate();
  return {
    prev: prev.toISOString(),
    baseline: baseline.toISOString(),
    due: prev > baseline,
  };
}

const cases = [
  // --- basic UTC ---
  {
    name: "utc_daily_due",
    cron: "0 7 * * *",
    timezone: "UTC",
    now: "2024-06-15T10:00:00.000Z",
    last_run_at: "2024-06-14T07:00:00.000Z",
    created_at: "2024-01-01T00:00:00.000Z",
  },
  {
    name: "utc_daily_not_due_same_window",
    cron: "0 7 * * *",
    timezone: "UTC",
    now: "2024-06-15T10:00:00.000Z",
    last_run_at: "2024-06-15T07:00:00.000Z",
    created_at: "2024-01-01T00:00:00.000Z",
  },
  {
    name: "utc_baseline_created_at",
    cron: "0 7 * * *",
    timezone: "UTC",
    now: "2024-06-15T10:00:00.000Z",
    last_run_at: null,
    created_at: "2024-06-10T00:00:00.000Z",
  },
  {
    name: "utc_hourly_step",
    cron: "0 */6 * * *",
    timezone: "UTC",
    now: "2024-06-15T14:30:00.000Z",
    last_run_at: "2024-06-15T06:00:00.000Z",
    created_at: "2024-01-01T00:00:00.000Z",
  },
  {
    name: "utc_minute_step",
    cron: "*/15 * * * *",
    timezone: "UTC",
    now: "2024-01-01T00:07:00.000Z",
    last_run_at: "2023-12-31T23:45:00.000Z",
    created_at: "2023-01-01T00:00:00.000Z",
  },
  {
    name: "utc_dom_first",
    cron: "0 0 1 * *",
    timezone: "UTC",
    now: "2024-02-15T12:00:00.000Z",
    last_run_at: "2024-01-01T00:00:00.000Z",
    created_at: "2023-01-01T00:00:00.000Z",
  },
  {
    name: "utc_range_hours",
    cron: "0 9-17 * * *",
    timezone: "UTC",
    now: "2024-05-01T12:30:00.000Z",
    last_run_at: "2024-05-01T09:00:00.000Z",
    created_at: "2024-01-01T00:00:00.000Z",
  },
  {
    name: "utc_list_dow",
    cron: "0 8 * * 1,3,5",
    timezone: "UTC",
    now: "2024-05-03T10:00:00.000Z", // Friday
    last_run_at: "2024-05-01T08:00:00.000Z", // Wednesday
    created_at: "2024-01-01T00:00:00.000Z",
  },
  // --- names ---
  {
    name: "utc_named_dow",
    cron: "0 9 * * MON-FRI",
    timezone: "UTC",
    now: "2024-05-06T12:00:00.000Z", // Monday
    last_run_at: "2024-05-03T09:00:00.000Z", // Friday
    created_at: "2024-01-01T00:00:00.000Z",
  },
  {
    name: "utc_named_month",
    cron: "0 0 1 JAN,JUN,DEC *",
    timezone: "UTC",
    now: "2024-06-15T00:00:00.000Z",
    last_run_at: "2024-01-01T00:00:00.000Z",
    created_at: "2023-01-01T00:00:00.000Z",
  },
  // --- 6-field (seconds) ---
  {
    name: "utc_six_field",
    cron: "0 0 7 * * *",
    timezone: "UTC",
    now: "2024-06-15T10:00:00.000Z",
    last_run_at: "2024-06-14T07:00:00.000Z",
    created_at: "2024-01-01T00:00:00.000Z",
  },
  {
    name: "utc_six_field_seconds_step",
    cron: "*/30 * * * * *",
    timezone: "UTC",
    now: "2024-06-15T10:00:20.000Z",
    last_run_at: "2024-06-15T09:59:30.000Z",
    created_at: "2024-01-01T00:00:00.000Z",
  },
  // --- America/New_York + DST ---
  {
    name: "ny_weekday_before_spring_dst",
    cron: "0 7 * * 1-5",
    timezone: "America/New_York",
    now: "2024-03-10T10:00:00.000Z", // DST starts 2024-03-10 02:00 local
    last_run_at: "2024-03-07T12:00:00.000Z",
    created_at: "2024-01-01T00:00:00.000Z",
  },
  {
    name: "ny_daily_after_spring_dst",
    cron: "0 7 * * *",
    timezone: "America/New_York",
    now: "2024-03-11T16:00:00.000Z",
    last_run_at: "2024-03-10T12:00:00.000Z",
    created_at: "2024-01-01T00:00:00.000Z",
  },
  {
    name: "ny_spring_forward_230am",
    // 2024-03-10 02:30 does not exist; prev before now should be stable
    cron: "30 2 * * *",
    timezone: "America/New_York",
    now: "2024-03-10T12:00:00.000Z",
    last_run_at: "2024-03-09T07:30:00.000Z",
    created_at: "2024-01-01T00:00:00.000Z",
  },
  {
    name: "ny_fall_back_130am",
    // 2024-11-03 01:30 occurs twice
    cron: "30 1 * * *",
    timezone: "America/New_York",
    now: "2024-11-03T10:00:00.000Z",
    last_run_at: "2024-11-02T05:30:00.000Z",
    created_at: "2024-01-01T00:00:00.000Z",
  },
  {
    name: "ny_after_fall_dst",
    cron: "0 7 * * *",
    timezone: "America/New_York",
    now: "2024-11-04T16:00:00.000Z",
    last_run_at: "2024-11-03T12:00:00.000Z",
    created_at: "2024-01-01T00:00:00.000Z",
  },
  {
    name: "ny_not_due_just_fired",
    cron: "0 7 * * *",
    timezone: "America/New_York",
    now: "2024-06-15T16:00:00.000Z",
    last_run_at: "2024-06-15T11:00:00.000Z", // 07:00 EDT
    created_at: "2024-01-01T00:00:00.000Z",
  },
  // --- Europe/London DST ---
  {
    name: "london_before_spring",
    cron: "0 9 * * MON-FRI",
    timezone: "Europe/London",
    now: "2024-03-29T12:00:00.000Z", // UK DST starts 2024-03-31
    last_run_at: "2024-03-28T09:00:00.000Z",
    created_at: "2024-01-01T00:00:00.000Z",
  },
  {
    name: "london_after_spring",
    cron: "0 9 * * MON-FRI",
    timezone: "Europe/London",
    now: "2024-04-02T12:00:00.000Z",
    last_run_at: "2024-03-29T09:00:00.000Z",
    created_at: "2024-01-01T00:00:00.000Z",
  },
  {
    name: "london_weekend_not_weekday_fire",
    cron: "0 9 * * MON-FRI",
    timezone: "Europe/London",
    now: "2024-03-31T12:00:00.000Z", // Sunday
    last_run_at: "2024-03-29T09:00:00.000Z",
    created_at: "2024-01-01T00:00:00.000Z",
  },
  // --- Asia / catch-up ---
  {
    name: "kolkata_daily",
    cron: "0 7 * * *",
    timezone: "Asia/Kolkata",
    now: "2024-08-01T05:00:00.000Z",
    last_run_at: "2024-07-31T01:30:00.000Z",
    created_at: "2024-01-01T00:00:00.000Z",
  },
  {
    name: "catchup_once_week_down",
    cron: "0 7 * * *",
    timezone: "UTC",
    now: "2024-06-20T10:00:00.000Z",
    last_run_at: "2024-06-10T07:00:00.000Z", // many missed days → one prev
    created_at: "2024-01-01T00:00:00.000Z",
  },
  {
    name: "dow_zero_sunday",
    cron: "0 6 * * 0",
    timezone: "UTC",
    now: "2024-05-06T08:00:00.000Z", // Monday
    last_run_at: "2024-04-28T06:00:00.000Z",
    created_at: "2024-01-01T00:00:00.000Z",
  },
  {
    name: "dow_seven_sunday",
    cron: "0 6 * * 7",
    timezone: "UTC",
    now: "2024-05-06T08:00:00.000Z",
    last_run_at: "2024-04-28T06:00:00.000Z",
    created_at: "2024-01-01T00:00:00.000Z",
  },
  {
    name: "dom_and_dow_or_semantics",
    cron: "0 12 15 * FRI",
    timezone: "UTC",
    now: "2024-05-17T15:00:00.000Z", // Fri May 17
    last_run_at: "2024-05-15T12:00:00.000Z", // Wed 15th
    created_at: "2024-01-01T00:00:00.000Z",
  },
  {
    name: "tz_null_means_utc",
    cron: "30 4 * * *",
    timezone: null,
    now: "2024-07-01T05:00:00.000Z",
    last_run_at: "2024-06-30T04:30:00.000Z",
    created_at: "2024-01-01T00:00:00.000Z",
  },
  {
    name: "fe_preset_weekdays_7am",
    cron: "0 7 * * 1-5",
    timezone: "America/Chicago",
    now: "2024-09-10T14:00:00.000Z",
    last_run_at: "2024-09-09T12:00:00.000Z",
    created_at: "2024-01-01T00:00:00.000Z",
  },
];

const out = {
  generator: "scripts/gen-schedule-tick-cron-fixtures.mjs",
  cron_parser: "cron-parser@4.9.0",
  deno_cite: "supabase/functions/schedule-tick/index.ts L36-41 L69",
  generated_at: new Date().toISOString(),
  cases: cases.map((c) => {
    const ev = evaluate(c);
    return { ...c, timezone: c.timezone || "UTC", expected: ev };
  }),
};

const dest = resolve(
  __dirname,
  "../backend_py/tests/fixtures/schedule_tick_cron.json",
);
writeFileSync(dest, JSON.stringify(out, null, 2) + "\n", "utf8");
console.log(`wrote ${out.cases.length} cases → ${dest}`);
