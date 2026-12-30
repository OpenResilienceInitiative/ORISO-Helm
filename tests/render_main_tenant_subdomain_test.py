#!/usr/bin/env python3
"""Helm#531: the main Träger comes from one value; unset keeps the previous output."""

from __future__ import annotations

import subprocess
from pathlib import Path

import yaml


ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = (
    "templates/nginx/tenantservice-public-root-ingress.yaml",
    "templates/nginx/tenantservice-public-root-noslash-ingress.yaml",
    "templates/traefik/middlewares.yaml",
    "templates/consultingtypeservice/consultingtypeservice-configmap-env.yaml",
    "templates/tenantservice/tenant-bootstrap-configmap.yaml",
)


ROUTES = (
    "traefik-rewrite-tenant-public-root",
    "tenantservice-public-root-ingress",
    "tenantservice-public-root-noslash-ingress",
)


def helm(*extra: str) -> subprocess.CompletedProcess:
    command = [
        "helm", "template", "main-tenant-test", str(ROOT),
        "-f", str(ROOT / "values.yaml.default"),
        "-f", str(ROOT / "tests/fixtures/values-render-domain.yaml"),
        "-f", str(ROOT / "secrets.yaml.default"),
        "-f", str(ROOT / "tests/fixtures/render-required-secrets.yaml"),
        "--set", "traefik.enabled=true", "--set", "signoz.orisoIngress.prepareRouteGateway=true",
        *extra,
    ]
    return subprocess.run(command, capture_output=True, text=True)


def rendered(*extra: str) -> tuple[dict[str, str], str]:
    result = helm(*extra)
    assert result.returncode == 0, result.stderr
    targets, setting = {}, None
    for doc in filter(None, yaml.safe_load_all(result.stdout)):
        name = doc["metadata"]["name"]
        if name in ROUTES and doc["kind"] == "Middleware":
            targets[name] = doc["spec"]["replacePathRegex"]["replacement"]
        if name in ROUTES and doc["kind"] == "Ingress":
            targets[name] = doc["metadata"]["annotations"]["nginx.ingress.kubernetes.io/rewrite-target"]
        if name == "consultingtypeservice-configmap-env":
            setting = doc["data"]["SETTING_MAIN_TENANT_SUBDOMAIN_FOR_SINGLE_DOMAIN_MULTITENANCY"]
    assert targets and setting is not None, "templates under test did not render"
    seed = next(
        doc["data"]["tenant-bootstrap.sql"]
        for doc in filter(None, yaml.safe_load_all(result.stdout))
        if doc["metadata"]["name"] == "tenant-bootstrap-sql"
    )
    expected = targets[ROUTES[0]].rsplit("/", 1)[1]
    assert f"(1,'caritas-berlin','{expected}'," in seed, "seeded tenant and rewrite disagree"
    return targets, setting


def test_unset_keeps_previous_values() -> None:
    targets, setting = rendered("--set-string", "global.keycloak.realm=some-realm")
    assert targets == dict.fromkeys(ROUTES, "/tenant/public/online-beratung")
    assert setting == "some-realm"


def test_one_value_drives_rewrite_and_setting() -> None:
    targets, setting = rendered("--set-string", "global.mainTenantSubdomain=traeger-a")
    assert targets == dict.fromkeys(ROUTES, "/tenant/public/traeger-a")
    assert setting == "traeger-a"
    assert rendered("--set-string", "global.mainTenantSubdomain=123")[1] == "123"


def test_invalid_subdomain_is_rejected() -> None:
    result = helm("--set-string", "global.mainTenantSubdomain=../admin")
    assert result.returncode != 0
    assert "global.mainTenantSubdomain" in result.stderr
    assert "reserved" in helm("--set-string", "global.mainTenantSubdomain=platform").stderr


if __name__ == "__main__":
    test_unset_keeps_previous_values()
    test_one_value_drives_rewrite_and_setting()
    test_invalid_subdomain_is_rejected()
    print("PASS: the main Träger subdomain is configurable")
