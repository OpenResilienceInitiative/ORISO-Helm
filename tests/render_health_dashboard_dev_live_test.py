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
import re
import sys
import unittest
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
from render_health_dashboard_ingress_auth_test import CHART_DIR, health_resources, render  # noqa: E402

OVERLAY = "values-dev-operator-access.yaml"
DEV_DOMAIN = "dev.oriso.org"
REALM = {"keycloak": {"realm": "online-beratung"}}
OIDC_KEYS = {"ORISO_DASHBOARD_OIDC_ISSUER", "ORISO_DASHBOARD_OIDC_CLIENT_ID"}


def dashboard_env(docs: list[dict]) -> dict[str, str]:
    container = health_resources(docs)["Deployment"]["spec"]["template"]["spec"]["containers"][0]
    return {item["name"]: item.get("value") for item in container["env"]}


def load(name: str) -> dict:
    return yaml.safe_load((CHART_DIR / name).read_text()) or {}


class HealthDashboardDevLiveOperatorAccessTest(unittest.TestCase):
    def test_runbook_selector_renders_the_client_for_the_live_realm(self) -> None:
        runbook = (CHART_DIR / "runbooks" / "health-dashboard-operator-access.md").read_text()
        selectors = re.findall(r"--show-only\s+(\S+)", runbook)
        self.assertEqual(len(selectors), 1)
        docs = render(OVERLAY, global_values=REALM, domain=DEV_DOMAIN, show_only=selectors[0])
        self.assertEqual(len(docs), 1)
        self.assertEqual(docs[0]["metadata"]["name"], "keycloak-configmap-data")
        realm = json.loads(docs[0]["data"]["realm.json"])
        client = next(client for client in realm["clients"] if client["clientId"] == "health-dashboard")
        self.assertEqual(client["redirectUris"], [f"https://{DEV_DOMAIN}/health/auth/callback"])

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
