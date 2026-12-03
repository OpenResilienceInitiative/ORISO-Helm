#!/usr/bin/env python3
"""Render guard for the Element Call container port (ORISO-ElementCall#53).

The Element Call image runs nginx as user 101. Kubernetes 1.33 does not let a
non-root process bind port 80, so the old image needed the
`net.ipv4.ip_unprivileged_port_start=0` pod sysctl. Images built after
ORISO-ElementCall#53 listen on 8080 and need no sysctl. `elementCall.containerPort`
selects the port the pinned image listens on; the Service keeps port 80 so the
ingresses do not change.
"""

from __future__ import annotations

import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml

CHART_DIR = Path(__file__).resolve().parents[1]
SYSCTL = {"name": "net.ipv4.ip_unprivileged_port_start", "value": "0"}


def render(element_call: dict | None = None, unset_port: bool = False,
           expect_error: bool = False) -> list[dict] | str:
    command = [
        "helm", "template", "caritas", str(CHART_DIR),
        "-f", str(CHART_DIR / "values.yaml.default"),
        "-f", str(CHART_DIR / "tests" / "fixtures" / "values-render-domain.yaml"),
        "-f", str(CHART_DIR / "secrets.yaml.default"),
        "-f", str(CHART_DIR / "tests" / "fixtures" / "render-required-secrets.yaml"),
        "--set-string", "global.secrets.redisdefaultPass=test-redis-password",
        "--set-string", "userService.smtpUser=smtp-canary-user",
        "--set-string", "userService.smtpPassword=smtp-canary-password",
        "--show-only", "templates/element-call/element-call-deployment.yaml",
        "--show-only", "templates/element-call/element-call-service.yaml",
    ]
    if unset_port:
        # A values file written before ORISO-ElementCall#53 has no containerPort.
        command += ["--set", "elementCall.containerPort=null"]
    with tempfile.TemporaryDirectory(prefix="element-call-port-") as directory:
        if element_call is not None:
            override = Path(directory) / "override.yaml"
            override.write_text(yaml.safe_dump({"elementCall": element_call}))
            command += ["-f", str(override)]
        result = subprocess.run(command, capture_output=True, text=True, check=False)
    if expect_error:
        if result.returncode == 0:
            raise AssertionError("Helm accepted an invalid elementCall.containerPort")
        return result.stderr
    if result.returncode != 0:
        raise AssertionError(result.stderr)
    return [doc for doc in yaml.safe_load_all(result.stdout) if doc]


def parts(docs: list[dict]) -> tuple[dict, dict, dict]:
    by_kind = {doc["kind"]: doc for doc in docs}
    pod = by_kind["Deployment"]["spec"]["template"]["spec"]
    return pod, pod["containers"][0], by_kind["Service"]


class ElementCallPortTest(unittest.TestCase):
    def assert_port(self, docs: list[dict], port: int) -> None:
        pod, container, service = parts(docs)
        self.assertEqual(container["ports"], [{"containerPort": port, "name": "http", "protocol": "TCP"}])
        for probe in ("livenessProbe", "readinessProbe"):
            self.assertEqual(container[probe]["httpGet"]["port"], "http")
        self.assertEqual(service["spec"]["ports"], [
            {"name": "http", "port": 80, "targetPort": "http", "protocol": "TCP"},
        ])
        self.assertTrue(pod["securityContext"]["runAsNonRoot"])
        self.assertEqual(pod["securityContext"]["runAsUser"], 101)

    def test_default_listens_on_8080_without_the_low_port_sysctl(self) -> None:
        docs = render()
        self.assert_port(docs, 8080)
        pod, _, _ = parts(docs)
        self.assertNotIn("sysctls", pod["securityContext"])

    def test_values_without_container_port_keep_the_legacy_port_80(self) -> None:
        # An older values file with an older image keeps working unchanged.
        docs = render(unset_port=True)
        self.assert_port(docs, 80)
        pod, _, _ = parts(docs)
        self.assertEqual(pod["securityContext"]["sysctls"], [SYSCTL])

    def test_explicit_port_80_keeps_the_sysctl(self) -> None:
        docs = render({"containerPort": 80})
        self.assert_port(docs, 80)
        self.assertEqual(parts(docs)[0]["securityContext"]["sysctls"], [SYSCTL])

    def test_rejects_ports_outside_the_tcp_range(self) -> None:
        for port in (0, 70000, "8080"):
            with self.subTest(port=port):
                error = render({"containerPort": port}, expect_error=True)
                self.assertIn("elementCall.containerPort", error)


if __name__ == "__main__":
    unittest.main()
