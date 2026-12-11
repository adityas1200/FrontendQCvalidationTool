"""Generate-time validate/repair loop (#9c).

Port of ``supabase/functions/_shared/script-gen-validate-loop.ts`` (L1–L475).
"""

from __future__ import annotations

import logging
import os
import re
import threading
import time
from contextlib import nullcontext
from typing import Any, Callable, ContextManager

from rtb_backend.browserless.runner import FunctionRunner, RunnerResult
from rtb_backend.browserless.timeouts import playwright_job_hard_cap_s
from rtb_backend.browserless.wrap import prepare_wrapped_script
from rtb_backend.jobs import playwright_runtime as pw_runtime
from rtb_backend.llm.client import call_agent
from rtb_backend.llm.fake import get_llm_transport_override
from rtb_backend.llm.json_parse import try_parse_json
from rtb_backend.script_gen.extraction_outcome import report_execution_retry_stop
from rtb_backend.script_gen.llm import recover_playwright_code, scripts_system_prompt
from rtb_backend.script_gen.report_login_safety import prepare_report_execution
from rtb_backend.script_gen.script_validation import (
    analyze_script_run,
    build_expectations,
    format_validation_for_agent,
)
from rtb_backend.script_gen.templates.nav_parse import parse_nav_steps_from_scenario

_log = logging.getLogger("rtb.script_gen.validate")

SCRIPT_VALIDATE_MAX_ATTEMPTS = 5

_STABLE_SKILLS = re.compile(
    r"^skill:(kpi|overview_kpi|activity_kpi|chart_show_data|geography_grid|record_count|date_refresh|trend_check)$"
)


def script_validate_max_attempts(*, payload: dict[str, Any] | None = None) -> int:
    raw = None
    if payload and payload.get("validate_max_attempts") is not None:
        raw = payload.get("validate_max_attempts")
    elif (os.environ.get("SCRIPT_VALIDATE_MAX_ATTEMPTS") or "").strip():
        raw = os.environ.get("SCRIPT_VALIDATE_MAX_ATTEMPTS")
    else:
        return SCRIPT_VALIDATE_MAX_ATTEMPTS
    try:
        n = int(raw)
    except (TypeError, ValueError):
        n = SCRIPT_VALIDATE_MAX_ATTEMPTS
    return max(1, min(n, 10))


def validation_enabled(*, force_skip: bool = False) -> bool:
    if force_skip:
        return False
    return os.environ.get("SCRIPT_VALIDATE_ON_GENERATE", "").strip().lower() != "false"


def browserless_token_configured() -> bool:
    return bool((os.environ.get("BROWSERLESS_TOKEN") or "").strip())


def is_browserless_launch_crash(report: dict[str, Any], run_payload: Any) -> bool:
    parts = [str(report.get("summary") or "")]
    for c in report.get("checks") or []:
        if isinstance(c, dict):
            parts.append(str(c.get("detail") or ""))
    if isinstance(run_payload, dict):
        parts.append(str(run_payload.get("error") or ""))
        parts.append(str(run_payload.get("message") or ""))
    blob = " ".join(p for p in parts if p)
    return bool(
        re.search(
            r"browserless\s+500|chromium failed to launch|chromium[\s\S]{0,40}crashed|"
            r"ws[- ]endpoint timeout|actively refused|os error 10061|tcp connect error|"
            r"connection refused|ECONNREFUSED",
            blob,
            re.I,
        )
    )


def _run_payload_from_runner(result: RunnerResult) -> dict[str, Any]:
    if not result.ok:
        return {
            "ok": False,
            "error": result.error_code or "VALIDATION_RUN_FAILED",
            "message": result.error_code or "browserless_error",
        }
    return result.payload if isinstance(result.payload, dict) else {"ok": True}


def execute_script_validation(
    db,
    *,
    scenario_id: str,
    code: str,
    target: str,
    filter_combinations: list[dict[str, Any]] | None = None,
    hard_deadline: float | None = None,
) -> dict[str, Any]:
    filters: list[dict[str, Any]] = []
    if filter_combinations:
        c = filter_combinations[0]
        filters = [
            {
                "label": c.get("label") or "combo_1",
                "filters": c.get("filters") or {},
            }
        ]
    tgt = "reference" if target == "reference" else "main"
    creds, report_url = pw_runtime._resolve_creds_and_url(db, scenario_id, tgt)
    prepared = prepare_report_execution(code)
    wrapped = prepare_wrapped_script(prepared, creds, report_url, filters)
    runner = pw_runtime._RUNNER_OVERRIDE or FunctionRunner()
    abort = threading.Event()
    deadline = hard_deadline or (time.monotonic() + playwright_job_hard_cap_s())
    if time.monotonic() > deadline:
        return {"ok": False, "error": "job_hard_cap", "message": "job_hard_cap"}
    try:
        result = runner.run(wrapped, abort_event=abort)
    except Exception as e:
        return {
            "ok": False,
            "error": "VALIDATION_RUN_EXCEPTION",
            "message": str(e)[:200],
        }
    return _run_payload_from_runner(result)


def repair_script_from_validation(
    *,
    previous_code: str,
    report: dict[str, Any],
    scenario: dict[str, Any],
    report_url: str,
    attempt: int,
    max_attempts: int,
    db=None,
) -> str | None:
    title = scenario.get("title") or ""
    desc = scenario.get("description") or ""
    sys_extra = (
        "You are the RTB script REPAIR agent. A validation run failed after generate/regenerate.\n"
        "Fix navigation, filters, and extraction. Return JSON only: { \"playwright_code\": \"...\" }\n"
        f"Attempt {attempt} of {max_attempts}."
    )
    user = "\n".join(
        [
            f"Scenario: {title}",
            f"Description: {desc}",
            f"Report URL: {report_url}",
            "",
            format_validation_for_agent(report, previous_code),
        ]
    )
    env = {
        "ANTHROPIC_API_KEY": os.environ.get("ANTHROPIC_API_KEY", "") or "test-key",
        "ANTHROPIC_BASE_URL": os.environ.get("ANTHROPIC_BASE_URL", "https://api.anthropic.com"),
        "CLAUDE_MODEL": os.environ.get("CLAUDE_MODEL", ""),
    }
    raw = call_agent(
        agent_key="scripts",
        messages=[
            {"role": "system", "content": f"{scripts_system_prompt()}\n\n{sys_extra}"},
            {"role": "user", "content": user},
        ],
        db=db,
        json_mode=True,
        transport=get_llm_transport_override(),
        env=env,
    )
    parsed = try_parse_json(raw) or {}
    code = str(parsed.get("playwright_code") or "").strip() if isinstance(parsed, dict) else ""
    if not code:
        code = recover_playwright_code(str(raw or "")) or ""
    if not code or not re.search(r"export\s+default", code):
        return None
    return code


def public_validation_shape(internal: dict[str, Any]) -> dict[str, Any]:
    """FE toast contract — no reports blob in job result_ref."""
    out: dict[str, Any] = {
        "enabled": bool(internal.get("enabled")),
        "passed": bool(internal.get("passed")),
        "attempts": int(internal.get("attempts") or 0),
        "max_attempts": int(internal.get("max_attempts") or SCRIPT_VALIDATE_MAX_ATTEMPTS),
    }
    if internal.get("skipped_reason"):
        out["skipped_reason"] = str(internal["skipped_reason"])
    if internal.get("error"):
        out["error"] = str(internal["error"])
    elif internal.get("enabled") and not internal.get("passed") and not internal.get("skipped_reason"):
        out["error"] = str(internal.get("last_summary") or "validation_failed")
    return out


def run_generate_validation_loop(
    db,
    *,
    scenario_id: str,
    scenario: dict[str, Any],
    target: str,
    report_url: str,
    initial_code: str,
    generated_by: str,
    meta: dict[str, Any] | None = None,
    filter_combos: list[dict[str, Any]] | None = None,
    force_skip: bool = False,
    force_max_attempts: int | None = None,
    hard_cap_started: float | None = None,
    slot_guard: Callable[[float], ContextManager[bool]] | None = None,
) -> dict[str, Any]:
    """Returns playwright_code, generated_by, validation dict, meta.

    ``slot_guard(deadline)`` (W5): context manager entered around EACH Browserless
    validate attempt only (never around LLM generate/repair). Yields False when no
    slot became free before ``deadline``. ``None`` = caller already holds a slot
    (orchestrate child inline auto-gen).
    """
    from rtb_backend.jobs.generate_script import generate_script_hard_cap_s

    max_attempts = script_validate_max_attempts(
        payload={"validate_max_attempts": force_max_attempts} if force_max_attempts else {}
    )
    enabled = validation_enabled(force_skip=force_skip)
    gb = generated_by or "skill:llm"
    trend_skill = "trend_check" in gb

    if trend_skill and enabled:
        return {
            "playwright_code": prepare_report_execution(initial_code),
            "generated_by": gb,
            "meta": meta,
            "validation": public_validation_shape(
                {
                    "enabled": False,
                    "passed": False,
                    "attempts": 0,
                    "max_attempts": max_attempts,
                    "skipped_reason": (
                        "trend_check template — skip Browserless validate so Generate returns immediately"
                    ),
                }
            ),
        }

    if not enabled:
        reason = "forceSkip" if force_skip else "SCRIPT_VALIDATE_ON_GENERATE=false"
        return {
            "playwright_code": prepare_report_execution(initial_code),
            "generated_by": gb,
            "meta": meta,
            "validation": public_validation_shape(
                {
                    "enabled": False,
                    "passed": False,
                    "attempts": 0,
                    "max_attempts": max_attempts,
                    "skipped_reason": reason,
                }
            ),
        }

    if not browserless_token_configured():
        return {
            "playwright_code": prepare_report_execution(initial_code),
            "generated_by": gb,
            "meta": meta,
            "validation": public_validation_shape(
                {
                    "enabled": False,
                    "passed": False,
                    "attempts": 0,
                    "max_attempts": max_attempts,
                    "skipped_reason": "BROWSERLESS_TOKEN not set — skipped validation run",
                }
            ),
        }

    started = hard_cap_started or time.monotonic()
    hard_deadline = started + float(generate_script_hard_cap_s())

    first_filters = (filter_combos or [{}])[0].get("filters") if filter_combos else {}
    filter_keys = list(first_filters.keys()) if isinstance(first_filters, dict) else []
    expectations = build_expectations(
        scenario=scenario,
        kind=gb,
        meta={**(meta or {}), "generated_by": gb},
        filter_keys=filter_keys,
    )
    meta_has_nav = isinstance((meta or {}).get("nav_steps"), list)
    if not meta_has_nav:
        allow_geo = expectations.get("extract") == "grid"
        expectations["navSteps"] = parse_nav_steps_from_scenario(scenario, allow_geography=allow_geo)

    code = prepare_report_execution(initial_code)
    reports_internal: list[dict[str, Any]] = []
    infra_retried = False
    slot_starved = False

    for attempt in range(1, max_attempts + 1):
        if time.monotonic() > hard_deadline:
            break
        guard = slot_guard(hard_deadline) if slot_guard is not None else nullcontext(True)
        with guard as have_slot:
            if not have_slot:
                slot_starved = True
                break
            run_payload = execute_script_validation(
                db,
                scenario_id=scenario_id,
                code=code,
                target=target,
                filter_combinations=filter_combos,
                hard_deadline=hard_deadline,
            )
        report = analyze_script_run(run_payload, expectations)
        login_failure = report_execution_retry_stop(run_payload)
        if login_failure:
            report["ok"] = False
            report["summary"] = f"Report sign-in stopped: {login_failure}"
            report.setdefault("checks", []).append(
                {"name": "runtime", "pass": False, "detail": login_failure}
            )
        report["attempt"] = attempt
        reports_internal.append(report)

        if report.get("ok"):
            return {
                "playwright_code": code,
                "generated_by": gb,
                "meta": meta,
                "validation": public_validation_shape(
                    {
                        "enabled": True,
                        "passed": True,
                        "attempts": attempt,
                        "max_attempts": max_attempts,
                    }
                ),
            }

        if login_failure:
            break

        if is_browserless_launch_crash(report, run_payload):
            if not infra_retried and attempt < max_attempts:
                infra_retried = True
                continue
            break

        if attempt >= max_attempts:
            break

        if _STABLE_SKILLS.match(gb):
            break

        if gb != "skill:llm" and not gb.startswith("skill:repair:"):
            break

        repaired = repair_script_from_validation(
            previous_code=code,
            report=report,
            scenario=scenario,
            report_url=report_url,
            attempt=attempt + 1,
            max_attempts=max_attempts,
            db=db,
        )
        if not repaired:
            break
        code = prepare_report_execution(repaired)
        gb = f"skill:repair:{attempt}"

    last_summary = reports_internal[-1].get("summary") if reports_internal else None
    if slot_starved and not reports_internal:
        last_summary = "browserless_busy"
    return {
        "playwright_code": code,
        "generated_by": gb,
        "meta": meta,
        "validation": public_validation_shape(
            {
                "enabled": True,
                "passed": False,
                "attempts": len(reports_internal),
                "max_attempts": max_attempts,
                "last_summary": last_summary,
            }
        ),
    }