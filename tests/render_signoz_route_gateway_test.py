#!/usr/bin/env python3
"""Preserve the public SigNoz contracts during the snippet-free cutover."""

from render_signoz_dev_observability_test import by_key, render

GATEWAY = "caritas-signoz-route-gateway"
PREPARE = "signoz.orisoIngress.prepareRouteGateway=true"
USE = "signoz.orisoIngress.useRouteGateway=true"
# values-dev.yaml turns both on; the earlier stages are set explicitly.
UNPREPARED = "signoz.orisoIngress.prepareRouteGateway=false"
UNUSED = "signoz.orisoIngress.useRouteGateway=false"
PREFIX = "nginx.ingress.kubernetes.io/"
ROUTES = ("caritas-signoz-rum-ingress", "caritas-signoz-e2e-ingress")


def dev(*settings):
    args = tuple(value for setting in settings for value in ("--set", setting))
    return by_key(render("values-dev.yaml", helm_args=args))


def path(ingress):
    return ingress["spec"]["rules"][0]["http"]["paths"][0]


def main():
    old, prepared, switched = dev(UNPREPARED, UNUSED), dev(PREPARE, UNUSED), dev()
    ui = ("Ingress", "caritas-signoz-ingress")
    redirect = ("Ingress", "caritas-signoz-slash-redirect")
    gateway_keys = {(kind, GATEWAY) for kind in ("Deployment", "ConfigMap", "Service", "PodDisruptionBudget")}
    assert gateway_keys.isdisjoint(old)
    assert gateway_keys <= prepared.keys()
    assert redirect not in prepared
    assert all(old[key] == prepared[key] for key in (ui, *(("Ingress", name) for name in ROUTES)))
    assert all(prepared[key] == switched[key] for key in gateway_keys)
    assert path(switched[ui]) == path(old[ui])
    assert path(switched[redirect])["path"] == "/(?-i:signoz)$"
    assert switched[redirect]["spec"]["tls"] == old[ui]["spec"]["tls"]
    expected_backend = {"service": {"name": GATEWAY, "port": {"name": "http"}}}
    assert path(switched[redirect])["backend"] == expected_backend
    for name in ROUTES:
        key = ("Ingress", name)
        assert path(switched[key]) == {**path(old[key]), "backend": expected_backend}
        assert switched[key]["metadata"]["annotations"] == {
            name: value for name, value in old[key]["metadata"]["annotations"].items()
            if name != PREFIX + "configuration-snippet"
        }
    for key in (ui, redirect):
        assert PREFIX + "configuration-snippet" not in switched[key]["metadata"]["annotations"]

    conf = switched[("ConfigMap", GATEWAY)]["data"]["nginx.conf"]
    assert "return 301 https://dev.oriso.org/signoz/$is_args$args;" in conf
    assert "proxy_pass http://caritas-signoz-otel-collector:4319/v1/metrics;" in conf
    assert "proxy_pass http://caritas-signoz-otel-collector:4321/v1/traces;" in conf
    assert 'if ($request_uri != "/signoz-e2e/v1/traces") { return 404; }' in conf
    # Collector errors can quote the request; both intake routes answer with a fixed body (#786).
    assert "proxy_intercept_errors on;" in conf
    error_page = "error_page " + " ".join(str(code) for code in [*range(400, 499), *range(500, 600)])
    assert conf.count(error_page + " /_oriso_otlp_error;") == 2
    assert "return 200 '{\"message\":\"request rejected\"}';" in conf
    assert "location = /_oriso_otlp_error {\n            internal;" in conf
    # Only a short numeric Retry-After may pass, never other collector text.
    assert ('map $upstream_http_retry_after $otlp_retry_after {\n        default "";\n'
            '        "~^[0-9]{1,3}$" $upstream_http_retry_after;\n    }') in conf
    assert "add_header Retry-After $otlp_retry_after always;" in conf
    pod = switched[("Deployment", GATEWAY)]["spec"]["template"]["spec"]
    assert pod["automountServiceAccountToken"] is False
    assert pod["containers"][0]["securityContext"]["readOnlyRootFilesystem"] is True
    for name in ("client_body", "proxy", "fastcgi", "uwsgi", "scgi"):
        assert f"{name}_temp_path /tmp/" in conf
    assert all("secret" not in volume for volume in pod["volumes"])

    rum_only = dev(PREPARE, USE, "signoz.orisoIngress.enabled=false",
                   "global.observability.e2eTraceIngest.enabled=false",
                   "signoz.otelCollector.ports.otlp-e2e.enabled=false",
                   "signoz.otelCollector.ports.otlp-rum.servicePort=4400")
    assert ui not in rum_only and redirect not in rum_only
    isolated = rum_only[("ConfigMap", GATEWAY)]["data"]["nginx.conf"]
    assert "http://caritas-signoz-otel-collector:4400/v1/metrics" in isolated
    assert "/v1/traces" not in isolated and "/signoz/" not in isolated
    assert isolated.count(" /_oriso_otlp_error;") == 1
    # Dev's vitals check needs Web Vitals, so it goes off with them.
    ui_only = dev(PREPARE, "global.observability.webVitals.enabled=false",
                  "signoz.orisoObservability.browserVitalsCheck.enabled=false",
                  "global.observability.e2eTraceIngest.enabled=false",
                  "signoz.otelCollector.ports.otlp-e2e.enabled=false")
    assert "_oriso_otlp_error" not in ui_only[("ConfigMap", GATEWAY)]["data"]["nginx.conf"]
    try:
        dev(UNPREPARED, USE)
    except AssertionError as error:
        assert "useRouteGateway=true requires" in str(error), error
    else:
        raise AssertionError("the gateway switch was allowed before preparation")
    print("PASS: staged SigNoz routes preserve auth and forward only their configured signal")


if __name__ == "__main__":
    main()
