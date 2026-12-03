#!/usr/bin/env python3
"""Render the live Dev upgrade shape for the HealthDashboard operator login (HealthDashboard#58).

The live Dev release is upgraded with the base values, secrets and the live
image pins, without `values-dev.yaml`. The operator opt-in in `values-dev.yaml`
therefore never reached the running Deployment: the pod had no
`ORISO_DASHBOARD_OIDC_*` settings and `/health/api/operator-session` answered
`{"login": null}`. `values-dev-operator-access.yaml` carries only the opt-in so
the live procedure can pass it on its own.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
from render_health_dashboard_ingress_auth_test import CHART_DIR, health_resources, render  # noqa: E402

OVERLAY = "values-dev-operator-access.yaml"
DEV_DOMAIN = "dev.oriso.org"
REALM = {"keycloak": {"realm": "online-beratung"}}
OIDC_KEYS = {"ORISO_DASHBOARD_OIDC_ISSUER", "ORISO_DASHBOARD_OIDC_CLIENT_ID"}
RUNBOOK = CHART_DIR / "runbooks" / "health-dashboard-operator-access.md"


def dashboard_env(docs: list[dict]) -> dict[str, str]:
    container = health_resources(docs)["Deployment"]["spec"]["template"]["spec"]["containers"][0]
    return {item["name"]: item.get("value") for item in container["env"]}


def load(name: str) -> dict:
    return yaml.safe_load((CHART_DIR / name).read_text()) or {}


class HealthDashboardDevLiveOperatorAccessTest(unittest.TestCase):
    def test_runbook_selector_renders_the_client_for_the_live_realm(self) -> None:
        selectors = re.findall(r"--show-only\s+(\S+)", RUNBOOK.read_text())
        self.assertEqual(len(selectors), 1)
        docs = render(OVERLAY, global_values=REALM, domain=DEV_DOMAIN, show_only=selectors[0])
        self.assertEqual(len(docs), 1)
        self.assertEqual(docs[0]["metadata"]["name"], "keycloak-configmap-data")
        realm = json.loads(docs[0]["data"]["realm.json"])
        client = next(client for client in realm["clients"] if client["clientId"] == "health-dashboard")
        self.assertEqual(client["redirectUris"], [f"https://{DEV_DOMAIN}/health/auth/callback"])

    def test_existing_client_repair_adds_only_basic_and_reads_back(self) -> None:
        calls = self.run_scope_repair()
        self.assertEqual([call[0] for call in calls], ["get", "get", "update", "get"])
        self.assertEqual(calls[2], [
            "update", "clients/dashboard-id/default-client-scopes/basic-id",
            "-r", "online-beratung", "-n",
        ])

    def test_existing_client_repair_stops_when_basic_is_missing_or_ambiguous(self) -> None:
        for scopes in ([], [{"id": "one", "name": "basic"}, {"id": "two", "name": "basic"}]):
            with self.subTest(scopes=scopes):
                calls = []
                with self.assertRaisesRegex(SystemExit, "Expected exactly one name=basic"):
                    self.run_scope_repair(scopes=scopes, calls=calls)
                self.assertFalse(any(call[0] == "update" for call in calls))

    def test_existing_client_repair_requires_successful_readback(self) -> None:
        with self.assertRaisesRegex(SystemExit, "Scope assignment not confirmed"):
            self.run_scope_repair(assigned=[])

    def run_scope_repair(self, scopes=None, assigned=None, calls=None):
        script = re.search(r"python3 - <<'PYTHON'\n(.*?)\nPYTHON", RUNBOOK.read_text(), re.DOTALL)
        self.assertIsNotNone(script)
        scopes = [{"id": "basic-id", "name": "basic"}] if scopes is None else scopes
        assigned = [{"name": "basic"}, {"name": "existing-scope"}] if assigned is None else assigned
        calls = [] if calls is None else calls

        def kubectl(command, **kwargs):
            self.assertEqual(command[:8], [
                "kubectl", "-n", "caritas", "exec", "deployment/keycloak", "-c", "keycloak", "--",
            ])
            self.assertEqual(command[8:10], ["sh", "-ec"])
            args = command[12:]
            calls.append(args)
            if args[:2] == ["get", "clients"]:
                return json.dumps([{"id": "dashboard-id", "clientId": "health-dashboard"}])
            if args[:2] == ["get", "client-scopes"]:
                return json.dumps(scopes)
            if args[0] == "update":
                return ""
            if args[:2] == ["get", "clients/dashboard-id/default-client-scopes"]:
                return json.dumps(assigned)
            self.fail(f"Unexpected operation: {args}")

        with patch("subprocess.check_output", side_effect=kubectl), patch("builtins.print"):
            exec(compile(script[1], str(RUNBOOK), "exec"), {})
        return calls

    def test_runbook_grants_the_role_using_its_authenticated_session(self) -> None:
        self.assert_runbook_admin_command(
            ["grant", "approved operator"], ["config", "add-roles"], expected_exit=0
        )

    def test_runbook_propagates_a_failed_admin_step_and_cleans_up(self) -> None:
        self.assert_runbook_admin_command(["configure"], ["config", "create"], expected_exit=19)

    def assert_runbook_admin_command(self, command: list[str], calls: list[str], expected_exit: int) -> None:
        pod_command = re.search(r"kubectl [^\n]+ -- sh (-e?c) '(.*?)'", RUNBOOK.read_text(), re.DOTALL)
        self.assertIsNotNone(pod_command)
        shell_flag, script = pod_command.groups()
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "calls"
            mock = Path(tmp) / "kcadm"
            mock.write_text("""#!/bin/sh
set -eu
operation=$1
while [ "$#" -gt 0 ]; do
    case "$1" in
        --config) config=$2; shift ;;
        --uusername) operator=$2; shift ;;
    esac
    shift
done
printf '%s\\n' "$operation" >> "$KCADM_TEST_LOG"
case "$operation" in
    config) printf 'session' > "$config" ;;
    create) test -s "$config"; exit 19 ;;
    add-roles) test -s "$config"; test "$operator" = "approved operator" ;;
    *) exit 20 ;;
esac
""")
            mock.chmod(0o700)
            script = script.replace("/opt/keycloak/bin/kcadm.sh", shlex.quote(str(mock)))
            script = script.replace("/tmp/kcadm-hd.config", str(Path(tmp) / "legacy.config"))
            result = subprocess.run(
                ["sh", shell_flag, script, "sh", *command],
                input="{}",
                text=True,
                capture_output=True,
                timeout=10,
                env={
                    "PATH": os.defpath,
                    "TMPDIR": tmp,
                    "KCADM_TEST_LOG": str(log),
                    "KEYCLOAK_ADMIN": "fake-admin",
                    "KEYCLOAK_ADMIN_PASSWORD": "fake-password",
                },
            )
            self.assertEqual(result.returncode, expected_exit, result.stderr)
            self.assertEqual(log.read_text().splitlines(), calls)
            self.assertEqual(sorted(Path(tmp).iterdir()), [log, mock])

    def test_live_dev_shape_without_overlay_has_no_operator_login(self) -> None:
        # Documents the defect: base values alone never enable the login.
        docs = render(global_values=REALM, domain=DEV_DOMAIN)
        self.assertFalse(OIDC_KEYS & dashboard_env(docs).keys())

    def test_overlay_puts_both_oidc_settings_on_the_dashboard_pod(self) -> None:
        docs = render(OVERLAY, global_values=REALM, domain=DEV_DOMAIN)
        env = dashboard_env(docs)
        self.assertEqual(
            env["ORISO_DASHBOARD_OIDC_ISSUER"],
            "https://dev.oriso.org/auth/realms/online-beratung",
        )
        self.assertEqual(env["ORISO_DASHBOARD_OIDC_CLIENT_ID"], "health-dashboard")
        ingress = health_resources(docs)["Ingress"]
        self.assertNotIn("nginx.ingress.kubernetes.io/auth-type", ingress["metadata"].get("annotations", {}))

    def test_overlay_keeps_the_public_service_and_other_workloads(self) -> None:
        without = render(global_values=REALM, domain=DEV_DOMAIN)
        with_overlay = render(OVERLAY, global_values=REALM, domain=DEV_DOMAIN)
        self.assertEqual(health_resources(without)["Service"], health_resources(with_overlay)["Service"])

        def workloads(docs: list[dict]) -> dict[str, dict]:
            return {
                f'{doc["kind"]}/{doc["metadata"]["name"]}': doc for doc in docs
                if doc["kind"] in {"Deployment", "StatefulSet", "DaemonSet"}
            }

        before, after = workloads(without), workloads(with_overlay)
        self.assertEqual(before.keys(), after.keys())
        changed = sorted(name for name in before if before[name] != after[name])
        self.assertEqual(changed, ["Deployment/health-auth-test-health-dashboard"])

    def test_overlay_holds_only_the_opt_in_and_matches_values_dev(self) -> None:
        overlay = load(OVERLAY)
        self.assertEqual(overlay, {
            "global": {"healthDashboardOperatorAccess": True},
            "healthDashboard": {"ingress": {"enabled": True, "basicAuth": False}},
        })
        dev = load("values-dev.yaml")
        self.assertEqual(
            dev["global"]["healthDashboardOperatorAccess"],
            overlay["global"]["healthDashboardOperatorAccess"],
        )
        self.assertEqual(dev["healthDashboard"]["ingress"]["basicAuth"], False)


if __name__ == "__main__":
    unittest.main()
