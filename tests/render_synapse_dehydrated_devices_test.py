#!/usr/bin/env python3
"""Render guard for ORISO-Frontend#2637 (B3): Synapse serves MSC3814 dehydrated
devices on Dev, so keys sent while a counsellor has no running device are parked
for their next login. Off by default until an environment opts in."""

from __future__ import annotations

import os
import subprocess
import sys

import yaml

CHART_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HELM_TIMEOUT_SECONDS = 180


def homeserver(*extra: str) -> dict:
    result = subprocess.run(
        [
            "helm",
            "template",
            "synapse-dehydrated-devices",
            CHART_DIR,
            "-f",
            os.path.join(CHART_DIR, "values.yaml.default"),
            "-f",
            os.path.join(CHART_DIR, "tests", "fixtures", "values-render-domain.yaml"),
            "-f",
            os.path.join(CHART_DIR, "secrets.yaml.default"),
            "-f",
            os.path.join(CHART_DIR, "tests", "fixtures", "render-required-secrets.yaml"),
            "--set-string",
            "global.secrets.redisdefaultPass=test-redis-password",
            *extra,
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=HELM_TIMEOUT_SECONDS,
    )
    if result.returncode:
        raise AssertionError(result.stderr)
    for document in yaml.safe_load_all(result.stdout):
        if document and document.get("kind") == "ConfigMap" and "homeserver.yaml" in (
            document.get("data") or {}
        ):
            return yaml.safe_load(document["data"]["homeserver.yaml"])
    raise AssertionError("homeserver.yaml ConfigMap not rendered")


def cts_overrides(*extra: str) -> str:
    result = subprocess.run(
        ["helm", "template", "synapse-dehydrated-devices", CHART_DIR,
         "-f", os.path.join(CHART_DIR, "values.yaml.default"),
         "-f", os.path.join(CHART_DIR, "tests", "fixtures", "values-render-domain.yaml"),
         "-f", os.path.join(CHART_DIR, "secrets.yaml.default"),
         "-f", os.path.join(CHART_DIR, "tests", "fixtures", "render-required-secrets.yaml"),
         "--set-string", "global.secrets.redisdefaultPass=test-redis-password", *extra],
        capture_output=True, text=True, check=False, timeout=HELM_TIMEOUT_SECONDS,
    )
    if result.returncode:
        raise AssertionError(result.stderr)
    for document in yaml.safe_load_all(result.stdout):
        if document and document.get("kind") == "ConfigMap" and (
            document.get("metadata", {}).get("name") == "consultingtypeservice-configmap-env"
        ):
            return document["data"]["RELEASE_TOGGLE_OVERRIDES"]
    raise AssertionError("consultingtypeservice-configmap-env not rendered")


def main() -> int:
    default = homeserver()["experimental_features"]
    assert "msc3814_enabled" not in default, default
    # Sliding sync must stay on whatever this switch does.
    assert default["msc3575_enabled"] is True, default

    dev = homeserver("-f", os.path.join(CHART_DIR, "values-dev.yaml"))
    assert dev["experimental_features"]["msc3814_enabled"] is True, dev["experimental_features"]
    assert dev["experimental_features"]["msc3575_enabled"] is True, dev["experimental_features"]

    # The Frontend only parks devices behind its release toggle.
    assert "enableDeviceDehydration=true" in cts_overrides(
        "-f", os.path.join(CHART_DIR, "values-dev.yaml")
    ).split(",")

    print("synapse dehydrated devices render: ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
