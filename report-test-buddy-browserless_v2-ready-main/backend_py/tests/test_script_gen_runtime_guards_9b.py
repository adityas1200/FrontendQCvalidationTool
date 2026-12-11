"""#9b V1/V2 — pure-Python runtime: no Node/Deno/supabase I/O from rtb_backend."""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

from rtb_backend.script_gen.assemble import try_working_templates
from rtb_backend.script_gen.llm import build_scripts_user_prompt, scripts_system_prompt
from rtb_backend.script_gen.templates._paths import SCRIPT_GEN_ROOT

RTB_BACKEND = Path(__file__).resolve().parents[1] / "src" / "rtb_backend"


def _iter_runtime_py() -> list[Path]:
    return sorted(p for p in RTB_BACKEND.rglob("*.py") if "__pycache__" not in p.parts)


def _is_supabase_filesystem_path(lit: str) -> bool:
    low = lit.replace("\\", "/").lower()
    if re.search(r"(?:\.\./|\./)supabase/", low):
        return True
    if "supabase/functions/_shared" in low:
        return True
    return False


def test_v0_generated_skeletons_static_without_extractor(tmp_path, monkeypatch):
    """Skeleton modules load at runtime; extract-mstr-assembler-skeletons.mjs must stay unused."""
    import builtins

    repo = Path(__file__).resolve().parents[2]
    extractor = repo / "scripts" / "extract-mstr-assembler-skeletons.mjs"
    moved = False
    if extractor.is_file():
        hid = tmp_path / "extract-mstr-assembler-skeletons.mjs.hidden"
        extractor.replace(hid)
        moved = True
    opened: list[str] = []
    real_open = builtins.open

    def track_open(file, *args, **kwargs):
        opened.append(str(file))
        return real_open(file, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", track_open)
    try:
        from rtb_backend.script_gen.templates.overview import assemble_kpi_script

        out = assemble_kpi_script(
            {
                "reportUrl": "https://example.invalid/r",
                "kpiLabels": ["NBRx"],
                "navSteps": [],
            }
        )
        assert "export default" in out
    finally:
        if moved:
            hid.replace(extractor)
    assert not any("extract-mstr-assembler-skeletons" in p for p in opened)


def test_v1_runtime_modules_do_not_spawn_node_or_read_supabase():
    """No subprocess/node/deno anywhere in rtb_backend; no supabase filesystem path literals."""
    offenders: list[str] = []
    for path in _iter_runtime_py():
        text = path.read_text(encoding="utf-8")
        rel = str(path.relative_to(RTB_BACKEND)).replace("\\", "/")
        try:
            tree = ast.parse(text)
        except SyntaxError:
            offenders.append(f"{rel}: unparseable")
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name == "subprocess" or alias.name.startswith("subprocess."):
                        offenders.append(f"{rel}: import subprocess")
            if isinstance(node, ast.ImportFrom) and (node.module or "") == "subprocess":
                offenders.append(f"{rel}: from subprocess import …")
            if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
                if node.value.id == "os" and node.attr in {"system", "popen", "spawn"}:
                    offenders.append(f"{rel}: os.{node.attr}")

        doc_ids: set[int] = set()
        for node in ast.walk(tree):
            if isinstance(
                node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
            ):
                if (
                    node.body
                    and isinstance(node.body[0], ast.Expr)
                    and isinstance(node.body[0].value, ast.Constant)
                    and isinstance(node.body[0].value.value, str)
                ):
                    doc_ids.add(id(node.body[0].value))

        for node in ast.walk(tree):
            if not (isinstance(node, ast.Constant) and isinstance(node.value, str)):
                continue
            if id(node) in doc_ids:
                continue
            lit = node.value
            low = lit.lower().replace("\\", "/")
            if lit.strip() in {"node", "deno"} or "mstr-assemble-cli" in low:
                offenders.append(f"{rel}: node/deno/cli literal {lit!r}")
            if "--experimental-strip-types" in lit:
                offenders.append(f"{rel}: strip-types CLI flag")
            if _is_supabase_filesystem_path(lit):
                offenders.append(f"{rel}: supabase/ filesystem path {lit!r}")

    assert not offenders, "Forbidden runtime coupling:\n" + "\n".join(sorted(set(offenders)))


def test_v1_try_working_templates_pure_python_no_node_env(monkeypatch):
    """Assemble works with PATH stripped of node (and without invoking it)."""
    monkeypatch.setenv("PATH", "")
    hit = try_working_templates(
        scenario={
            "title": "SQL only",
            "description": "SQL-only warehouse row count — no UI scrape steps.",
            "type": "warehouse_match",
            "reports": {"name": "R", "kpi_config": {}},
        },
        existing_script=None,
        target="main",
        report_url="https://example.invalid/report",
    )
    assert hit is None


def test_v2_llm_assets_load_with_supabase_absent(tmp_path, monkeypatch):
    """Prompt assets are under script_gen/assets — work when supabase/ is gone."""
    assets = SCRIPT_GEN_ROOT / "assets"
    assert (assets / "scripts_system_prompt.txt").is_file()
    assert (assets / "ui_context_note_main.txt").is_file()
    assert (assets / "ui_context_note_reference.txt").is_file()

    work = tmp_path / "app"
    work.mkdir()
    monkeypatch.chdir(work)
    assert not (work / "supabase").exists()

    sys_p = scripts_system_prompt()
    assert len(sys_p) > 1000
    user = build_scripts_user_prompt(
        scenario={"title": "T", "description": "D", "reports": {"kpi_config": []}},
        target_url="https://r.example",
        filter_combos=[],
        cred=None,
        is_reference_target=False,
        main_should_use_reference_source=False,
    )
    assert "Scenario: T" in user


def test_v2_template_references_are_under_script_gen():
    refs = SCRIPT_GEN_ROOT / "references"
    assert (refs / "browserless-chart-showdata.js").is_file()
    assert (refs / "browserless-record-count.js").is_file()
    assert (SCRIPT_GEN_ROOT / "filter_core.js").is_file()
    chart = (refs / "browserless-chart-showdata.js").resolve()
    assert "supabase" not in str(chart).replace("\\", "/").lower()


def test_v3_trend_assemble_throws_like_deno():
    """CRLF chart reference → extractChartAfterGrain hook miss (Deno L581–584)."""
    from rtb_backend.script_gen.templates.trend import assemble_trend_check_script

    with pytest.raises(RuntimeError, match="extractChartAfterGrain"):
        assemble_trend_check_script(
            {
                "reportUrl": "https://example.invalid/r",
                "chartTitle": "Overall Performance",
                "timeGrain": "Monthly",
                "navSteps": ["Performance"],
            }
        )
