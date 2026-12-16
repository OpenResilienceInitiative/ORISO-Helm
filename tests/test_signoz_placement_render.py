"""Dev runs the central SigNoz stack on its own tainted worker (#701).

Every SigNoz workload selects the node and tolerates its taint; nothing else
does, so the apps stay on the other workers. The node agent keeps tolerating
every taint. The cluster collector and MCP server hooks render nothing when
empty."""

import json
import unittest

from render_signoz_dev_observability_test import by_key, render

SELECTOR = {"oriso.io/node-role": "signoz"}
TAINT = {"key": "oriso.io/node-role", "operator": "Equal", "value": "signoz", "effect": "NoSchedule"}
SIGNOZ = {
    ("ClickHouseInstallation", "caritas-clickhouse"),
    ("StatefulSet", "caritas-zookeeper"),
    ("Deployment", "caritas-clickhouse-operator"),
    ("StatefulSet", "caritas-signoz"),
    ("Deployment", "caritas-signoz-otel-collector"),
    ("Deployment", "caritas-k8s-infra-otel-deployment"),
    ("Deployment", "signoz-mcp-server"),
}


def pod_spec(doc):
    spec = doc.get("spec") or {}
    kind = doc.get("kind")
    if kind in {"Deployment", "StatefulSet", "DaemonSet", "Job"}:
        return spec["template"]["spec"]
    if kind == "CronJob":
        return spec["jobTemplate"]["spec"]["template"]["spec"]
    if kind == "ClickHouseInstallation":
        return spec["templates"]["podTemplates"][0]["spec"]
    return None


def pods(*helm_args):
    docs = by_key(render("values-dev.yaml", helm_args=helm_args))
    return {key: pod_spec(doc) for key, doc in docs.items() if pod_spec(doc) is not None}


class SignozPlacementRenderTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dev = pods()

    def test_signoz_stack_selects_the_signoz_node(self):
        self.assertLessEqual(SIGNOZ, set(self.dev))
        for key in SIGNOZ:
            with self.subTest(workload=key):
                self.assertEqual(self.dev[key]["nodeSelector"], SELECTOR)
                self.assertEqual(self.dev[key]["tolerations"], [TAINT])
        migrator = [key for key in self.dev if key[1].startswith("signoz-telemetrystore-migrator")]
        self.assertTrue(migrator)
        for key in migrator:
            self.assertEqual(self.dev[key]["nodeSelector"], SELECTOR)

    def test_nothing_else_tolerates_the_taint(self):
        backup = ("CronJob", "caritas-signoz-data-protection-backup")
        for key, pod in self.dev.items():
            if key in SIGNOZ or key == backup or key[1].startswith("signoz-telemetrystore-migrator"):
                continue
            with self.subTest(workload=key):
                self.assertNotIn(TAINT, pod.get("tolerations") or [])
                self.assertNotEqual(pod.get("nodeSelector"), SELECTOR)
        # The backup follows the SigNoz pod by affinity and so needs its toleration.
        self.assertEqual(self.dev[backup]["tolerations"], [TAINT])
        # The node agent still runs on every node, the SigNoz node included.
        agent = self.dev["DaemonSet", "caritas-k8s-infra-otel-agent"]
        self.assertEqual(agent["tolerations"], [{"operator": "Exists"}])
        self.assertNotIn("nodeSelector", agent)

    def test_empty_umbrella_hooks_render_nothing(self):
        args = []
        for key, empty in (("signozCollector.clusterNodeSelector", {}), ("signozCollector.clusterTolerations", []),
                           ("signoz.orisoMcpServer.nodeSelector", {}), ("signoz.orisoMcpServer.tolerations", [])):
            args += ["--set-json", f"{key}={json.dumps(empty)}"]
        unset = pods(*args)
        for key in (("Deployment", "caritas-k8s-infra-otel-deployment"), ("Deployment", "signoz-mcp-server")):
            with self.subTest(workload=key):
                self.assertNotIn("nodeSelector", unset[key])
                self.assertNotIn("tolerations", unset[key])


if __name__ == "__main__":
    unittest.main()
