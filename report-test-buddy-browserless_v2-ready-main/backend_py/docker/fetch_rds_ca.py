"""Build-time only: download the AWS RDS CA bundle and verify it before baking it in.

Usage (Dockerfile): python /tmp/fetch_rds_ca.py <url> <dest>
Honours HTTPS_PROXY/https_proxy (build args). Trusts certifi, plus the optional corporate
CA in PIP_CERT when set. Fails the build if the download is not a loadable PEM bundle.
"""

from __future__ import annotations

import os
import ssl
import sys
import urllib.request


def main(url: str, dest: str) -> int:
    ctx = ssl.create_default_context()
    try:
        import certifi

        ctx.load_verify_locations(cafile=certifi.where())
    except Exception:
        pass
    extra = os.environ.get("PIP_CERT")
    if extra and os.path.isfile(extra):
        ctx.load_verify_locations(cafile=extra)

    with urllib.request.urlopen(url, context=ctx, timeout=60) as resp:  # noqa: S310 (fixed https URL)
        data = resp.read()

    text = data.decode("ascii")
    count = text.count("-----BEGIN CERTIFICATE-----")
    if count < 1 or count != text.count("-----END CERTIFICATE-----"):
        raise SystemExit(f"RDS CA bundle from {url} is not a PEM certificate bundle")
    with open(dest, "w", encoding="ascii", newline="\n") as fh:
        fh.write(text)
    # Must load as a trust store (same thing libpq does with sslrootcert).
    ssl.create_default_context(cafile=dest)
    os.chmod(dest, 0o644)
    print(f"RDS CA bundle: {count} certificates -> {dest}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1], sys.argv[2]))
