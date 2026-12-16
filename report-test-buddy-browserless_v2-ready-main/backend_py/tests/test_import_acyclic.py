"""Fresh-subprocess imports catch circular-import crashes ECS would hit at boot.

In-process pytest imports can mask order bugs once a package is partially loaded.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

BACKEND_PY = Path(__file__).resolve().parents[1]
SRC = BACKEND_PY / "src"

# API boot + worker entry modules that previously sat on the import cycle.
_ACYCLIC_MODULES = (
    "rtb_backend.main",
    "rtb_backend.screens.routes",
    "rtb_backend.screens.service",
    "rtb_backend.screens.writes",
    "rtb_backend.runs.service",
    "rtb_backend.scenarios.results_service",
    "rtb_backend.scenarios.service",
    "rtb_backend.scenarios.result_status",
    "rtb_backend.jobs.orchestrate_exec",
    "rtb_backend.jobs.orchestrate",
    "rtb_backend.jobs.finalize",
)


def _fresh_import(module: str) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env["PYTHONPATH"] = str(SRC)
    return subprocess.run(
        [sys.executable, "-c", f"import {module}; print('IMPORT OK', {module!r})"],
        cwd=str(BACKEND_PY),
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


@pytest.mark.parametrize("module", _ACYCLIC_MODULES)
def test_fresh_subprocess_import(module: str) -> None:
    proc = _fresh_import(module)
    assert proc.returncode == 0, (
        f"fresh import of {module} failed\n"
        f"stdout:\n{proc.stdout}\nstderr:\n{proc.stderr}"
    )
    assert "IMPORT OK" in proc.stdout
