#!/usr/bin/env python3
"""MANUAL spike (Y1/Z3) — NOT pytest. Local Browserless only; never prints secrets.

Where inputs come from
----------------------
* Scripts: **local files you export yourself** under
  ``backend_py/.data/spike-input/*.js`` (gitignored). Fake DB data is NOT used.
  Optionally pass extra ``.js`` paths as positional args.
* Login URL + username: CLI args ``--login-url`` / ``--username``.
* MSTR password: **interactive getpass only** — never from file, argv, or env.

Outputs (local only)
--------------------
* ``backend_py/.data/spike-browserless/*.function.json`` — masked extracted JSON
* screenshots under ``backend_py/.data/spike-browserless/screenshots/`` only
* Never writes the password into files or stdout.

Windows PowerShell (this machine)
---------------------------------
::

  cd <repo>\\FrontendQCvalidationTool\\report-test-buddy-browserless_v2-ready-main

  # 1) Export 2–3 real dossier scripts into the gitignored input folder:
  New-Item -ItemType Directory -Force backend_py\\.data\\spike-input | Out-Null
  # copy your scripts as sample1.js sample2.js sample3.js

  # 2) Token (typed; not stored in history if you avoid paste into profile scripts):
  $env:BROWSERLESS_TOKEN = Read-Host "BROWSERLESS_TOKEN"

  # 3) Local Browserless vs remote (proxy):
  $env:BROWSERLESS_HOST = "http://127.0.0.1:3000"
  $env:BROWSERLESS_OSS = "true"
  $env:NO_PROXY = "localhost,127.0.0.1"
  # If Browserless is remote behind a corporate proxy:
  # $env:HTTPS_PROXY = "http://your-proxy:port"
  # Keep NO_PROXY so local API/Postgres stay direct.

  # 4) Python venv on this laptop:
  $py = "$env:LOCALAPPDATA\\rtb-backend-py-venv\\Scripts\\python.exe"

  & $py scripts\\spike_browserless_function_vs_cdp.py `
    --login-url "https://your-mstr-login/" `
    --username "your.user"

  # Password prompt appears (getpass). Then compare Option B:
  npm install playwright-core --no-save
  node scripts\\spike_browserless_cdp.mjs
"""

from __future__ import annotations

import argparse
import getpass
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend_py" / "src"))

from rtb_backend.browserless.client import post_function  # noqa: E402
from rtb_backend.browserless.errors import mask_browserless_payload  # noqa: E402
from rtb_backend.browserless.kpis import extract_kpis_from_run  # noqa: E402
from rtb_backend.browserless.wrap import prepare_wrapped_script, wrap_log_safe_summary  # noqa: E402

OUT = ROOT / "backend_py" / ".data" / "spike-browserless"
INPUT_DIR = ROOT / "backend_py" / ".data" / "spike-input"
SHOTS = OUT / "screenshots"


def _strip_screenshots(obj: object) -> object:
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            if "screenshot" in str(k).lower():
                continue
            out[k] = _strip_screenshots(v)
        return out
    if isinstance(obj, list):
        return [_strip_screenshots(x) for x in obj]
    return obj


def _save_screenshots_local(name: str, raw: object) -> None:
    """Persist any screenshot_b64 / data URLs to local files only; strip from JSON dumps."""
    SHOTS.mkdir(parents=True, exist_ok=True)
    if not isinstance(raw, dict):
        return
    candidates: list[tuple[str, str]] = []

    def walk(o: object, path: str) -> None:
        if isinstance(o, dict):
            for k, v in o.items():
                p = f"{path}.{k}" if path else str(k)
                if isinstance(v, str) and "screenshot" in str(k).lower() and len(v) > 64:
                    candidates.append((p, v))
                else:
                    walk(v, p)
        elif isinstance(o, list):
            for i, v in enumerate(o):
                walk(v, f"{path}[{i}]")

    walk(raw, "")
    for i, (_path, val) in enumerate(candidates):
        b64 = val
        if b64.startswith("data:") and "," in b64:
            b64 = b64.split(",", 1)[1]
        try:
            import base64

            data = base64.b64decode(b64, validate=False)
        except Exception:
            continue
        (SHOTS / f"{name}.{i}.png").write_bytes(data)


def _assert_no_password(text: str, password: str) -> None:
    if password and password in text:
        raise RuntimeError("spike_output_contains_password")


def _load_scripts(extra: list[Path]) -> list[tuple[str, str]]:
    scripts: list[tuple[str, str]] = []
    if INPUT_DIR.is_dir():
        for p in sorted(INPUT_DIR.glob("*.js")):
            scripts.append((p.name, p.read_text(encoding="utf-8")))
    for p in extra:
        scripts.append((p.name, p.read_text(encoding="utf-8")))
    # de-dupe by name, prefer explicit args last
    by_name: dict[str, str] = {}
    for name, src in scripts:
        by_name[name] = src
    return list(by_name.items())


def main() -> int:
    parser = argparse.ArgumentParser(description="Browserless /function spike (local files + getpass)")
    parser.add_argument("--login-url", required=True, help="MSTR / report login URL")
    parser.add_argument("--username", required=True, help="MSTR username (not a secret ref)")
    parser.add_argument(
        "scripts",
        nargs="*",
        type=Path,
        help="Optional extra .js paths (default: backend_py/.data/spike-input/*.js)",
    )
    args = parser.parse_args()

    token = (os.environ.get("BROWSERLESS_TOKEN") or "").strip()
    if not token:
        print("Set BROWSERLESS_TOKEN via Read-Host (do not commit).", file=sys.stderr)
        return 2

    loaded = _load_scripts(list(args.scripts))
    if len(loaded) < 2:
        print(
            f"Need 2–3 real scripts under {INPUT_DIR} (gitignored) or as argv .js paths. "
            f"Found {len(loaded)}.",
            file=sys.stderr,
        )
        return 2
    if len(loaded) > 3:
        loaded = loaded[:3]

    password = getpass.getpass("MSTR password (not echoed, not saved): ")
    if not password:
        print("Password required (getpass).", file=sys.stderr)
        return 2

    OUT.mkdir(parents=True, exist_ok=True)
    SHOTS.mkdir(parents=True, exist_ok=True)

    creds = {"username": args.username, "password": password}
    summary = []
    for name, code in loaded:
        # Never put password into wrap summary logs
        wrap_log_safe_summary(code_len=len(code), wrapped_len=0, has_creds=True)
        wrapped = prepare_wrapped_script(code, creds, args.login_url, [])
        wrap_log_safe_summary(code_len=len(code), wrapped_len=len(wrapped), has_creds=True)
        try:
            raw = post_function(code=wrapped, context={})
        except Exception as e:
            err = mask_browserless_payload(
                str(e), password=password, username=args.username, token=token
            )
            err_s = str(err)
            _assert_no_password(err_s, password)
            (OUT / f"{name}.function.error.txt").write_text(err_s, encoding="utf-8")
            summary.append({"name": name, "path": "function", "ok": False, "error": err_s[:200]})
            print(f"FAIL function {name}: {err_s[:200]}")
            continue

        _save_screenshots_local(name, raw)
        safe = mask_browserless_payload(
            raw, password=password, username=args.username, token=token
        )
        safe = _strip_screenshots(safe)
        dump = json.dumps(safe, indent=2, ensure_ascii=True)[:200_000]
        _assert_no_password(dump, password)
        (OUT / f"{name}.function.json").write_text(dump, encoding="utf-8")
        kpis = extract_kpis_from_run({"extracted": safe.get("data", safe) if isinstance(safe, dict) else safe})
        kpi_dump = json.dumps(kpis, indent=2, ensure_ascii=True)
        _assert_no_password(kpi_dump, password)
        (OUT / f"{name}.function.kpis.json").write_text(kpi_dump, encoding="utf-8")
        summary.append({"name": name, "path": "function", "ok": True, "kpis": kpis})
        print(f"OK function {name} kpis_keys={list(kpis) if isinstance(kpis, dict) else type(kpis)}")

    summary_text = json.dumps(summary, indent=2, ensure_ascii=True)
    _assert_no_password(summary_text, password)
    (OUT / "summary.json").write_text(summary_text, encoding="utf-8")
    # Drop password from process locals before exit messaging
    creds.clear()
    password = ""
    print(f"\nWrote {OUT} (screenshots under {SHOTS})")
    print("Next: node scripts/spike_browserless_cdp.mjs  (same spike-input/*.js)")
    print(
        "Recommend: if KPIs match on real dossier scripts → Option A (/function only); "
        "if login/isolation diverges → Option B (Node CDP runner in image)."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
