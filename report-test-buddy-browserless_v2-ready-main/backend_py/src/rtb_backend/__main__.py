from __future__ import annotations

import argparse
import logging
import os
import sys


def _configure_worker_logging() -> None:
    # Without this the worker's INFO lines (worker_start/worker_stop) are dropped
    # by Python's default WARNING level and the process looks silent.
    logging.basicConfig(
        level=logging.INFO,
        stream=sys.stdout,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )


def run_worker_cli(argv: list[str]) -> int:
    """Exit codes: 0 clean stop, 1 crashed, 2 missing configuration."""
    _configure_worker_logging()
    log = logging.getLogger("rtb.worker")
    parser = argparse.ArgumentParser(prog="rtb_backend worker")
    parser.add_argument("--poll-idle-s", type=float, default=1.0)
    parser.add_argument("--lease-seconds", type=int, default=120)
    wargs = parser.parse_args(argv)

    from rtb_backend.config import get_settings
    from rtb_backend.jobs.worker import run_worker_loop, worker_config_problems

    missing = worker_config_problems(get_settings().database_url, os.environ)
    if missing:
        log.error(
            "worker_config_error missing=%s — set these environment variables and retry",
            ",".join(missing),
        )
        log.info("worker_stop reason=config_error")
        return 2
    try:
        run_worker_loop(
            poll_idle_s=wargs.poll_idle_s,
            lease_seconds_arg=wargs.lease_seconds,
        )
    except Exception:
        return 1  # traceback + worker_stop already logged by run_worker_loop
    return 0


def main(argv: list[str] | None = None) -> None:
    args = list(sys.argv[1:] if argv is None else argv)
    if args and args[0] == "worker":
        sys.exit(run_worker_cli(args[1:]))

    if args and args[0] == "scheduler":
        # Optional standalone entry — same tick code as worker-embedded loop (#12).
        from rtb_backend.jobs.schedule_tick import run_scheduler_loop

        run_scheduler_loop()
        return

    from rtb_backend.cli.create_admin import main as cli_main

    cli_main(args)


if __name__ == "__main__":
    main()
