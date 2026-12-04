"""The cluster collector and the MCP server can be placed on a dedicated SigNoz node.

The SigNoz subcharts already take nodeSelector/tolerations; these two umbrella
workloads did not, so a tainted SigNoz node could not hold the whole stack."""

import json
import unittest

from render_signoz_dev_observability_test import by_key, render

SELECTOR = {"oriso.io/node-role": "signoz"}
TOLERATIONS = [{"key": "oriso.io/node-role", "operator": "Equal", "value": "signoz", "effect": "NoSchedule"}]
WORKLOADS = {
    "caritas-k8s-infra-otel-deployment": ("signozCollector.clusterNodeSelector", "signozCollector.clusterTolerations"),
    "signoz-mcp-server": ("signoz.orisoMcpServer.nodeSelector", "signoz.orisoMcpServer.tolerations"),
}


def pods(*helm_args):
    chart = by_key(render("values-dev.yaml", helm_args=helm_args))
    return {name: chart["Deployment", name]["spec"]["template"]["spec"] for name in WORKLOADS}


class SignozPlacementRenderTest(unittest.TestCase):
    def test_unset_by_default(self):
        for name, pod in pods().items():
            with self.subTest(workload=name):
                self.assertNotIn("nodeSelector", pod)
                self.assertNotIn("tolerations", pod)

    def test_selector_and_tolerations_render(self):
        args = []
        for selector_key, tolerations_key in WORKLOADS.values():
            args += ["--set-json", f"{selector_key}={json.dumps(SELECTOR)}",
                     "--set-json", f"{tolerations_key}={json.dumps(TOLERATIONS)}"]
        placed = pods(*args)
        for name, pod in placed.items():
            with self.subTest(workload=name):
                self.assertEqual(pod["nodeSelector"], SELECTOR)
                self.assertEqual(pod["tolerations"], TOLERATIONS)
        # The node agent DaemonSet keeps running on every node, the SigNoz node included.
        agent = by_key(render("values-dev.yaml", helm_args=tuple(args)))["DaemonSet", "caritas-k8s-infra-otel-agent"]
        self.assertEqual(agent["spec"]["template"]["spec"]["tolerations"], [{"operator": "Exists"}])
        self.assertNotIn("nodeSelector", agent["spec"]["template"]["spec"])


if __name__ == "__main__":
    unittest.main()
