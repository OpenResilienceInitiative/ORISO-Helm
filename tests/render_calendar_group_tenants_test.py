#!/usr/bin/env python3
"""Verify digital group appointments (UserService#1845) are off by default and reach UserService."""

from __future__ import annotations

import os
import subprocess

import yaml

CHART_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KEY = "CALENDAR_GROUPS_MATRIX_IDENTITY_TENANTS"


def render(tenants: str | None = None) -> list[dict]:
    command = [
        "helm", "template", "calendar-group-tenants-test", CHART_DIR,
        "-f", os.path.join(CHART_DIR, "values.yaml.default"),
        "-f", os.path.join(CHART_DIR, "tests/fixtures/values-render-domain.yaml"),
        "-f", os.path.join(CHART_DIR, "secrets.yaml.default"),
        "-f", os.path.join(CHART_DIR, "tests/fixtures/render-required-secrets.yaml"),
        "--set-string", "userService.smtpUser=smtp-canary-user",
        "--set-string", "userService.smtpPassword=smtp-canary-password",
    ]
    if tenants is not None:
        command += ["--set-string", f"userService.calendarGroups.matrixIdentityTenants={tenants}"]
    result = subprocess.run(command, capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stderr
    return [doc for doc in yaml.safe_load_all(result.stdout) if isinstance(doc, dict)]


def test_calendar_group_tenants_are_empty_by_default_and_wired() -> None:
    for requested, expected in ((None, ""), ("2", "2")):
        documents = render(requested)
        configmap = next(
            doc for doc in documents
            if doc.get("kind") == "ConfigMap"
            and doc.get("metadata", {}).get("name") == "userservice-configmap-env"
        )
        assert configmap["data"][KEY] == expected
        deployment = next(
            doc for doc in documents
            if doc.get("kind") == "Deployment"
            and "userservice" in doc.get("metadata", {}).get("name", "")
        )
        env = deployment["spec"]["template"]["spec"]["containers"][0]["env"]
        entry = next(item for item in env if item["name"] == KEY)
        assert entry["valueFrom"]["configMapKeyRef"] == {
            "name": "userservice-configmap-env",
            "key": KEY,
        }


if __name__ == "__main__":
    test_calendar_group_tenants_are_empty_by_default_and_wired()
    print("PASS: digital group appointment tenants are empty by default and wired")
