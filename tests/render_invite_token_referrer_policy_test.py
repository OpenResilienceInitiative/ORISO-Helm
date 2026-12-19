#!/usr/bin/env python3
"""Edge follow-ups of ORISO-Frontend#1684 (group-chat invite token out of the URL).

- The frontend sends the invite token in the X-Invite-Token request header. Every
  UserService route that carries a CORS allow-list (NGINX and the Traefik mirror)
  lists it, so a cross-origin preflight for the invite endpoints is not refused.
- The app answers every response with Referrer-Policy: same-origin, in both
  ingress-nginx modes (snippet and standard route policy) and on Traefik. The
  header replaces the frontend container's weaker value. Keycloak (/auth) keeps its
  own no-referrer, and /admin and the API routes keep what their backends send.
- The app routes move from main-ingress to main-ingress-app. Helm and Argo CD must
  update main-ingress before they create main-ingress-app, or the ingress-nginx
  admission webhook refuses the overlapping host and path.
"""

import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from render_signoz_dev_observability_test import by_key, render  # noqa: E402

PREFIX = "nginx.ingress.kubernetes.io/"
HEADER = "X-Invite-Token"
REFERRER = "same-origin"
MODE = "nginxController.useStandardRoutePolicies"
OVERLAYS = ((), ("values-dev.yaml",), ("values-pre-dev.yaml",), ("values-prod.yaml",))
TRAEFIK = ("--set", "traefik.enabled=true", "--set", "signoz.orisoIngress.prepareRouteGateway=true")
# The three UserService operations that take X-Invite-Token (api/userservice.yaml on
# ORISO-UserService dev), as the browser calls them through the edge.
INVITE_URIS = (
    "/service/users/chat/42/invite-context",
    "/service/users/chat/!room:matrix.example.org/assign",
    "/service/users/chat-series/7/join-requests",
)
FRONTEND_PATHS = ("/", "/static", "/public", "/error.400.html")
UNCHANGED_PATHS = ("/auth", "/admin")


def ingresses(docs):
    return {name: doc for (kind, name), doc in docs.items() if kind == "Ingress"}


def paths(ingress):
    return [
        path
        for rule in ingress["spec"].get("rules", [])
        for path in rule.get("http", {}).get("paths", [])
    ]


def allow_list(value):
    return [item.strip() for item in value.split(",") if item.strip()]


def userservice_cors_routes(docs):
    found = {}
    for name, ingress in ingresses(docs).items():
        annotations = ingress["metadata"].get("annotations", {})
        if PREFIX + "cors-allow-headers" not in annotations:
            continue
        if any(p["backend"]["service"]["name"] == "userservice" for p in paths(ingress)):
            found[name] = allow_list(annotations[PREFIX + "cors-allow-headers"])
    return found


def regex_owner(docs, uri):
    """Name of the regex Ingress ingress-nginx picks for uri (longest matching path wins)."""
    candidates = [
        (len(p["path"]), name)
        for name, ingress in ingresses(docs).items()
        for p in paths(ingress)
        if p.get("pathType") == "ImplementationSpecific" and re.match(p["path"], uri)
    ]
    assert candidates, uri
    return max(candidates)[1]


def assert_invite_header(docs, label):
    routes = userservice_cors_routes(docs)
    assert "userservice-rewrite-ingress" in routes, label
    for name, headers in routes.items():
        assert HEADER in headers, f"{label}: {name} must allow {HEADER}"
    lists = {tuple(headers) for headers in routes.values()}
    assert len(lists) == 1, f"{label}: UserService CORS allow-lists drifted apart: {routes}"
    for uri in INVITE_URIS:
        owner = regex_owner(docs, uri)
        assert owner in routes and HEADER in routes[owner], (label, uri, owner)


def ingress_for(docs, path, service):
    owners = [
        (name, ingress)
        for name, ingress in ingresses(docs).items()
        for p in paths(ingress)
        if p["path"] == path and p["backend"]["service"]["name"] == service
    ]
    assert len(owners) == 1, (path, [name for name, _ in owners])
    return owners[0]


def response_headers(docs, ingress):
    """Response headers the ingress sets, in either controller mode."""
    annotations = ingress["metadata"].get("annotations", {})
    headers = {}
    snippet = annotations.get(PREFIX + "configuration-snippet", "")
    for name, value in re.findall(r"add_header\s+([\w-]+)\s+'([^']*)'\s+always;", snippet):
        headers[name] = value
    for name, value in re.findall(r'more_set_headers\s+"([\w-]+):\s*([^"]*)";', snippet):
        headers[name] = value
    reference = annotations.get(PREFIX + "custom-headers")
    if reference:
        namespace, config_map = reference.split("/", 1)
        data = docs[("ConfigMap", config_map)]
        assert data["metadata"]["namespace"] == namespace
        headers.update(data["data"])
    return headers


def assert_referrer_policy(docs, label, standard):
    for path in FRONTEND_PATHS:
        name, ingress = ingress_for(docs, path, "frontend")
        headers = response_headers(docs, ingress)
        assert headers.get("Referrer-Policy") == REFERRER, f"{label}: {name} {path} lacks Referrer-Policy"
        assert headers.get("Permissions-Policy", "").startswith("camera=(self "), f"{label}: {name} lost Permissions-Policy"
        annotations = ingress["metadata"]["annotations"]
        assert annotations.get(PREFIX + "ssl-redirect") == "true", (label, name)
        assert "cert-manager.io/cluster-issuer" not in annotations or name == "main-ingress", (
            f"{label}: {name} must reuse the main-ingress certificate, not request a second one")
        if standard:
            assert PREFIX + "configuration-snippet" not in annotations, (label, name)
        else:
            assert re.search(r'more_set_headers\s+"Referrer-Policy:\s*same-origin";', annotations[PREFIX + "configuration-snippet"]), (
                f"{label}: the snippet must replace, not append to, the frontend's own Referrer-Policy")
    for path, service in (("/auth", "keycloak"), ("/admin", "admin")):
        name, ingress = ingress_for(docs, path, service)
        assert "Referrer-Policy" not in response_headers(docs, ingress), f"{label}: {name} must keep {service}'s own Referrer-Policy"
    controller = docs.get(("ConfigMap", "ingress-nginx-controller"))
    if controller and standard:
        allowed = allow_list(controller["data"]["global-allowed-response-headers"])
        assert {"Permissions-Policy", "Referrer-Policy"} <= set(allowed), (label, allowed)


def assert_traefik(docs):
    tdocs = [doc for doc in docs.values() if doc.get("apiVersion") == "traefik.io/v1alpha1"]
    middlewares = {d["metadata"]["name"]: d["spec"] for d in tdocs if d["kind"] == "Middleware"}
    cors = middlewares["traefik-cors-service"]["headers"]["accessControlAllowHeaders"]
    assert HEADER in cors, cors
    nginx = userservice_cors_routes(docs)["userservice-rewrite-ingress"]
    assert cors == nginx, "Traefik and NGINX must allow the same UserService request headers"

    def referrer(route):
        values = [middlewares[m["name"]].get("headers", {}).get("referrerPolicy") for m in route.get("middlewares", [])]
        return [value for value in values if value]

    main_routes = {
        match.group(1): route
        for doc in tdocs if doc["kind"] == "IngressRoute" and doc["spec"]["entryPoints"] == ["websecure"]
        for route in doc["spec"]["routes"]
        for match in [re.fullmatch(r"Host\(`dev\.oriso\.org`\) && PathPrefix\(`([^`]*)`\)", route["match"])]
        if match
    }
    for path in FRONTEND_PATHS:
        assert referrer(main_routes[path]) == [REFERRER], (path, referrer(main_routes[path]))
    for path in (*UNCHANGED_PATHS, "/service/users"):
        assert referrer(main_routes[path]) == [], path


def assert_rollout_order(docs):
    """Helm applies one kind in template order, Argo CD by name: main-ingress comes first."""
    names = [doc["metadata"]["name"] for doc in docs if doc["kind"] == "Ingress"]
    assert names.index("main-ingress") < names.index("main-ingress-app"), names


def main():
    assert_rollout_order(render())
    for overlay in OVERLAYS:
        docs = by_key(render(*overlay))
        label = "+".join(overlay) or "defaults"
        controller = docs.get(("ConfigMap", "ingress-nginx-controller"))
        standard = bool(controller) and "global-allowed-response-headers" in controller["data"]
        assert_invite_header(docs, label)
        assert_referrer_policy(docs, label, standard)

    for mode in ("false", "true"):
        docs = by_key(render(helm_args=("--set", f"{MODE}={mode}")))
        assert_referrer_policy(docs, f"{MODE}={mode}", mode == "true")
        external = by_key(render(helm_args=("--set", f"{MODE}={mode}", "--set", "nginxController.enabled=false")))
        assert_referrer_policy(external, f"external controller, {MODE}={mode}", mode == "true")

    assert_traefik(by_key(render("values-dev.yaml", helm_args=TRAEFIK)))
    print("PASS: UserService routes allow X-Invite-Token and the app sends Referrer-Policy: same-origin")


if __name__ == "__main__":
    main()
