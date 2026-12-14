Optional corporate root CA for **build-time pip only** (e.g. behind a TLS-inspecting proxy).

Put the PEM file here as `bayer-proxy-root-ca.crt` (or pass another name via
`--build-arg CORP_CA_FILE=<name>.crt`). It is used only while `pip install` runs and is
deleted from the build layer afterwards; it is NOT added to the runtime trust store.
`*.crt` / `*.pem` in this folder are git-ignored. Not needed for builds in AWS.
