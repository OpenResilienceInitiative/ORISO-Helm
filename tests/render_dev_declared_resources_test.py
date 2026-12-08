#!/usr/bin/env python3
"""Every long-running container on Dev declares CPU and memory requests and limits (#583)."""

from pathlib import Path
import subprocess
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[1]
FLAGS = [
    "-f", "values.yaml.default", "-f", "secrets.yaml.default",
    "-f", "tests/fixtures/values-render-domain.yaml", "-f", "tests/fixtures/render-required-secrets.yaml",
    "--set-string", "global.emailBrandingName=Render Test Platform",
    "--set-string", "global.emailLegalOrganisationName=Render Test Foundation",
    "--set-string", "global.secrets.redisdefaultPass=test-redis-password",
    "--set-string", "userService.smtpUser=smtp-validation-user",
    "--set-string", "userService.smtpPassword=smtp-validation-password",
]
# MariaDB's values come from Helm#691.
SKIPPED = {"mariadb"}
# No CPU limit by choice: pinned in render_signoz_dev_observability_test.py (#474).
ALLOWED = {
    "clickhouse/clickhouse limits.cpu",
    # The SigNoz route gateway template fixes its resources (10m/32Mi, 128Mi memory limit); Dev measured 1m CPU (#536).
    "declared-signoz-route-gateway/nginx limits.cpu",
}


def containers():
    out = subprocess.run(
        ["helm", "template", "declared", ".", *FLAGS, "-f", "values-dev.yaml"],
        cwd=ROOT, check=True, capture_output=True, text=True, encoding="utf-8",
    ).stdout
    for doc in yaml.safe_load_all(out):
        if not doc:
            continue
        if doc["kind"] in ("Deployment", "StatefulSet", "DaemonSet"):
            for c in doc["spec"]["template"]["spec"]["containers"]:
                yield f"{doc['metadata']['name']}/{c['name']}", c.get("resources") or {}
        elif doc["kind"] == "ClickHouseInstallation":
            for template in doc["spec"]["templates"]["podTemplates"]:
                for c in template["spec"]["containers"]:
                    yield f"clickhouse/{c['name']}", c.get("resources") or {}


class DevDeclaredResourcesTest(unittest.TestCase):
    def test_every_container_declares_requests_and_limits(self):
        missing = []
        for name, resources in containers():
            if name.split("/")[0] in SKIPPED:
                continue
            for kind in ("requests", "limits"):
                for unit in ("cpu", "memory"):
                    if not (resources.get(kind) or {}).get(unit):
                        missing.append(f"{name} {kind}.{unit}")
        self.assertEqual([m for m in missing if m not in ALLOWED], [])


if __name__ == "__main__":
    unittest.main()
