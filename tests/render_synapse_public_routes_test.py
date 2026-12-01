#!/usr/bin/env python3
"""Public ingresses route only the Matrix client API and /_synapse/client to Synapse."""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
CLOSED = ("/_synapse", "/_synapse/admin", "/_synapse/admin/v1/server_version", "/_synapse/metrics")


def main() -> None:
    result = subprocess.run(
        [
            "helm", "template", "synapse-routes", str(ROOT),
            "-f", str(ROOT / "values.yaml.default"),
            "-f", str(ROOT / "tests/fixtures/values-render-domain.yaml"),
            "-f", str(ROOT / "tests/fixtures/values-public-entry-render.yaml"),
        ],
        capture_output=True, text=True, encoding="utf-8", check=True,
    )
    paths = [
        (ingress["metadata"]["name"], path["path"])
        for ingress in yaml.safe_load_all(result.stdout)
        if ingress and ingress.get("kind") == "Ingress"
        for rule in ingress["spec"]["rules"]
        for path in rule["http"]["paths"]
        if path["backend"]["service"]["name"] == "matrix-synapse"
    ]
    # ingress-nginx matches every path on a use-regex host as a case-insensitive prefix regex.
    for uri in CLOSED:
        hits = [entry for entry in paths if re.match(entry[1], uri, re.I)]
        assert not hits, f"{uri} must not be routed to Synapse: {hits}"
    for uri in ("/_matrix/client/versions", "/_synapse/client/oidc/callback"):
        assert any(re.match(path, uri, re.I) for _, path in paths), f"{uri} must stay routed"
    print("PASS: Synapse public routes")


if __name__ == "__main__":
    main()
