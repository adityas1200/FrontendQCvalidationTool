from __future__ import annotations

import argparse
import sys


def main(argv: list[str] | None = None) -> None:
    args = list(sys.argv[1:] if argv is None else argv)
    if args and args[0] == "worker":
        from rtb_backend.jobs.worker import run_worker_loop

        parser = argparse.ArgumentParser(prog="rtb_backend worker")
        parser.add_argument("--poll-idle-s", type=float, default=1.0)
        parser.add_argument("--lease-seconds", type=int, default=120)
        wargs = parser.parse_args(args[1:])
        run_worker_loop(
            poll_idle_s=wargs.poll_idle_s,
            lease_seconds_arg=wargs.lease_seconds,
        )
        return

    if args and args[0] == "scheduler":
        # Optional standalone entry — same tick code as worker-embedded loop (#12).
        from rtb_backend.jobs.schedule_tick import run_scheduler_loop

        run_scheduler_loop()
        return

    from rtb_backend.cli.create_admin import main as cli_main

    cli_main(args)


if __name__ == "__main__":
    main()
