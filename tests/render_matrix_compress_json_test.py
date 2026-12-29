#!/usr/bin/env python3
"""Render contract for compressing Synapse's JSON at the Traefik edge (ORISO-Frontend#3159).

- Off by default: no compress Middleware and no route refers to one.
- On (as on Dev): one Middleware that compresses application/json only, from 1 KiB, attached to
  the GET/HEAD variants of /_matrix and /_synapse/client and to nothing else. Matrix returns
  tokens to POST requests only (login, register, refresh), so those answers stay uncompressed.
- A route without a body limit has no GET/HEAD variant of its own, so the render fails.
"""

import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from render_signoz_dev_observability_test import CHART_DIR, render  # noqa: E402

NAME = "traefik-compress-matrix-json"
TRAEFIK = ("--set", "traefik.enabled=true")
ON = (*TRAEFIK, "--set", "matrix.compressClientJson.enabled=true")
NON_GET = "!Method(`GET`) && !Method(`HEAD`)"


def routes(docs):
    for doc in docs:
        if doc["kind"] == "IngressRoute":
            for route in doc["spec"]["routes"]:
                yield doc["metadata"]["name"], route


def compressed(docs):
    return sorted(
        (name, re.sub(r"^Host\(`[^`]+`\) && ", "", route["match"]))
        for name, route in routes(docs)
        if NAME in [m["name"] for m in route.get("middlewares", [])]
    )


def check_default():
    for overlays in ((), ("values-prod.yaml",)):
        docs = render(*overlays, helm_args=TRAEFIK)
        assert not [d for d in docs if d["kind"] == "Middleware" and d["metadata"]["name"] == NAME], overlays
        assert compressed(docs) == [], overlays


def check_on(docs):
    middleware = [d for d in docs if d["kind"] == "Middleware" and d["metadata"]["name"] == NAME]
    assert len(middleware) == 1, middleware
    assert middleware[0]["spec"] == {
        "compress": {"includedContentTypes": ["application/json"], "minResponseBodyBytes": 1024}
    }, middleware[0]["spec"]

    assert compressed(docs) == [
        ("matrix-client-ingress-traefik", "PathPrefix(`/_matrix`)"),
        ("matrix-client-ingress-traefik", "PathPrefix(`/_synapse/client`)"),
    ], compressed(docs)

    # The other methods of the same paths, and the login route, keep their middlewares.
    for name, route in routes(docs):
        if NON_GET in route["match"] or "login" in route["match"]:
            assert NAME not in [m["name"] for m in route.get("middlewares", [])], route["match"]


def check_needs_body_limit():
    command = [
        "helm", "template", "caritas", CHART_DIR, "--namespace", "caritas",
        "-f", os.path.join(CHART_DIR, "values.yaml.default"),
        "-f", os.path.join(CHART_DIR, "tests/fixtures/values-render-domain.yaml"),
        "-f", os.path.join(CHART_DIR, "secrets.yaml.default"),
        "-f", os.path.join(CHART_DIR, "tests/fixtures/render-required-secrets.yaml"),
        "--set-string", "global.secrets.redisdefaultPass=test-redis-password",
        "--set-string", "userService.smtpUser=smtp-test-user",
        "--set-string", "userService.smtpPassword=smtp-test-password",
        "--set-string", "global.emailLegalOrganisationName=ORISO",
        *ON, "--set-string", "matrix.maxUploadSize=0",
    ]
    result = subprocess.run(command, capture_output=True, text=True, check=False)
    assert result.returncode != 0 and "GET-only middlewares need a body limit" in result.stderr, result.stderr[-400:]


def main():
    check_default()
    check_on(render(helm_args=ON))
    # Dev opts in (Frontend#3159).
    check_on(render("values-dev.yaml", helm_args=TRAEFIK))
    check_needs_body_limit()
    print("matrix compress json render contract: ok")


if __name__ == "__main__":
    main()
