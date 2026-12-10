from __future__ import annotations

import sys

from rtb_backend.cli.create_admin import main as cli_main


def main() -> None:
    # python -m rtb_backend create-admin
    cli_main(sys.argv[1:])


if __name__ == "__main__":
    main()
