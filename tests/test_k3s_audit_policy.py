"""The Dev audit policy (Helm#799) logs who did what, but never request or response bodies."""

import unittest
from pathlib import Path

import yaml

RUNBOOKS = Path(__file__).resolve().parents[1] / "runbooks"


class K3sAuditPolicyTest(unittest.TestCase):
    def setUp(self) -> None:
        self.rules = yaml.safe_load((RUNBOOKS / "dev-k3s-audit-policy.yaml").read_text(encoding="utf-8"))["rules"]
        args = yaml.safe_load((RUNBOOKS / "dev-k3s-audit-config.yaml").read_text(encoding="utf-8"))["kube-apiserver-arg"]
        self.args = dict(arg.split("=", 1) for arg in args)

    def test_no_rule_logs_bodies(self) -> None:
        self.assertLessEqual({rule["level"] for rule in self.rules}, {"None", "Metadata"})

    def test_secret_reads_and_exec_are_logged_before_any_exclusion(self) -> None:
        logged = set()
        for rule in self.rules:
            if rule["level"] == "None":
                break
            self.assertNotIn("verbs", rule)
            logged |= {name for group in rule["resources"] for name in group["resources"]}
        self.assertLessEqual(
            {"secrets", "configmaps", "serviceaccounts/token", "pods/exec", "pods/attach", "pods/portforward",
             "pods/ephemeralcontainers", "pods/proxy", "services/proxy", "nodes/proxy"},
            logged,
        )

    def test_every_other_change_is_logged(self) -> None:
        self.assertEqual(
            self.rules[-2:],
            [{"level": "Metadata", "verbs": ["create", "update", "patch", "delete", "deletecollection"]}, {"level": "None"}],
        )

    def test_runbook_installs_the_policy_where_k3s_reads_it(self) -> None:
        runbook = (RUNBOOKS / "dev-k3s-audit-logging.md").read_text(encoding="utf-8")
        self.assertIn(f"install -m 600 dev-k3s-audit-policy.yaml {self.args['audit-policy-file']}\n", runbook)

    def test_log_files_are_limited(self) -> None:
        for name in ("audit-log-maxage", "audit-log-maxbackup", "audit-log-maxsize"):
            self.assertGreater(int(self.args[name]), 0, name)  # 0 means no limit


if __name__ == "__main__":
    unittest.main()
