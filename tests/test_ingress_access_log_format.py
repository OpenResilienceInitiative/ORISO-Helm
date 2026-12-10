#!/usr/bin/env python3
"""Keep the ingress access log path-only in the chart and the Dev runbooks (Helm#637).

Dev's public traffic goes through an external ingress-nginx controller that
the chart does not manage (``nginxController.enabled: false``). Its
configuration record is runbooks/dev-ingress-controller.md, and
runbooks/dev-ingress-http2.md holds the patch that applies the format. The
chart's own controller ConfigMap carries the reviewed path-only format.

Magic-link and password-reset tokens travel as query parameters, so a format
that logs ``$request``, ``$request_uri`` or ``$args`` writes them to the log.
This test fails when the copies drift apart, or when any of them logs a
variable outside the reviewed allowlist (query string, client address,
cookies, headers and other request identifiers).
"""

import json
import re
import shlex
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
CHART_CONFIGMAP = ROOT / "templates/nginx/ingress-nginx-controller-configmap.yaml"
CONTROLLER_RUNBOOK = ROOT / "runbooks/dev-ingress-controller.md"
PATCH_RUNBOOK = ROOT / "runbooks/dev-ingress-http2.md"

KEY = "log-format-upstream"
# Every variable the reviewed format may log. An allowlist, because the
# leaking variables are open-ended ($arg_*, $cookie_*, $http_*,
# $sent_http_location, $upstream_http_*, $proxy_protocol_addr, ...). nginx
# lowercases variable names, so names are compared in lower case.
ALLOWED = {
    "time_local",
    "time_iso8601",
    "request_method",
    "uri",
    "server_protocol",
    "status",
    "body_bytes_sent",
    "bytes_sent",
    "request_length",
    "request_time",
    "proxy_upstream_name",
    "proxy_alternative_upstream_name",
    "upstream_addr",
    "upstream_status",
    "upstream_response_time",
    "upstream_response_length",
    "req_id",
}
REQUIRED = {"uri", "status", "req_id"}
VARIABLE = re.compile(r"\$\{?([A-Za-z_][A-Za-z0-9_]*)")
PATCH_COMMAND = re.compile(r"kubectl -n ingress-nginx patch configmap.*?\n```", re.S)


def variables(log_format: str) -> list[str]:
    return [name.lower() for name in VARIABLE.findall(log_format)]


def chart_format() -> str:
    """Read the YAML scalar from the template; it must be literal and defined once."""
    template = CHART_CONFIGMAP.read_text(encoding="utf-8")
    lines = template.splitlines()
    starts = [i for i, line in enumerate(lines) if line.strip().startswith(f"{KEY}:")]
    if len(starts) != 1:
        raise AssertionError(f"{KEY} must be defined exactly once in {CHART_CONFIGMAP.name}")
    start = starts[0]
    indent = len(lines[start]) - len(lines[start].lstrip())
    block = [lines[start]]
    for line in lines[start + 1 :]:
        if not line.strip() or len(line) - len(line.lstrip()) <= indent:
            break
        block.append(line)
    text = "\n".join(block)
    if "{{" in text:
        raise AssertionError(f"{KEY} in the chart must stay a literal value")
    return yaml.safe_load(text)[KEY]


def controller_runbook_format() -> str:
    """Read the documented ConfigMap block of the external Dev controller."""
    text = CONTROLLER_RUNBOOK.read_text(encoding="utf-8")
    heading = "## ConfigMap `ingress-nginx/ingress-nginx-controller`"
    if heading not in text:
        raise AssertionError(f"{CONTROLLER_RUNBOOK.name} lost the heading {heading!r}")
    section = re.split(r"^## ", text.split(heading, 1)[1], maxsplit=1, flags=re.M)[0]
    block = re.search(r"```yaml\n(.*?)```", section, re.S)
    data = yaml.safe_load(block.group(1)).get("data", {}) if block else {}
    if KEY not in data:
        raise AssertionError(f"the ConfigMap block in {CONTROLLER_RUNBOOK.name} has no {KEY}")
    return data[KEY]


def patch_runbook_formats() -> list[str]:
    """Read every value an operator patch command in the HTTP/2 runbook writes."""
    formats = []
    for command in PATCH_COMMAND.findall(PATCH_RUNBOOK.read_text(encoding="utf-8")):
        if KEY not in command:
            continue
        # Single quotes keep the shell from expanding $uri and friends to "".
        if not re.search(r"(?:--patch[ =]|-p )'", command):
            raise AssertionError(f"the {KEY} patch must pass its JSON in single quotes")
        arguments = shlex.split(command.removesuffix("```").replace("\\\n", " "))
        patch = next(
            arg.split("=", 1)[1] if arg.startswith("--patch=") else arguments[i + 1]
            for i, arg in enumerate(arguments)
            if arg in ("--patch", "-p") or arg.startswith("--patch=")
        )
        formats.append(json.loads(patch)["data"][KEY])
    if not formats:
        raise AssertionError(f"{PATCH_RUNBOOK.name} has no ConfigMap patch for {KEY}")
    return formats


def offending_variables(log_format: str) -> list[str]:
    return [name for name in variables(log_format) if name not in ALLOWED]


class IngressAccessLogFormatTest(unittest.TestCase):
    def test_runbooks_apply_the_chart_format(self) -> None:
        expected = chart_format()
        self.assertEqual(controller_runbook_format(), expected)
        for log_format in patch_runbook_formats():
            self.assertEqual(log_format, expected)

    def test_format_logs_the_path_only(self) -> None:
        for source, log_format in (
            ("chart", chart_format()),
            ("controller runbook", controller_runbook_format()),
            *(("patch runbook", value) for value in patch_runbook_formats()),
        ):
            with self.subTest(source=source):
                self.assertEqual(offending_variables(log_format), [])
                self.assertTrue(REQUIRED <= set(variables(log_format)))

    def test_checker_rejects_the_ingress_nginx_default(self) -> None:
        # The upstream controller default, shortened to its identifying fields.
        default = (
            '$remote_addr - $remote_user [$time_local] "$request" $status '
            '$body_bytes_sent "$http_referer" "$http_user_agent" $request_length '
            "$request_time [$proxy_upstream_name] $req_id"
        )
        self.assertEqual(
            offending_variables(default),
            ["remote_addr", "remote_user", "request", "http_referer", "http_user_agent"],
        )
        self.assertEqual(
            offending_variables(
                "$Request_URI ${args} $arg_token $sent_http_location $proxy_protocol_addr"
            ),
            ["request_uri", "args", "arg_token", "sent_http_location", "proxy_protocol_addr"],
        )


if __name__ == "__main__":
    unittest.main()
