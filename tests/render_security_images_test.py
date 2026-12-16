"""Regression checks for the #751 staging overlay and package guard."""

from pathlib import Path
import sys
import tempfile
import unittest

import yaml

from render_signoz_dev_observability_test import by_key, render

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts/security-images"))
from values import overlay
from check import verify


def report(target, entrypoint, packages):
    ref = f"registry.example/security/{target}@sha256:" + "a" * 64
    if target != "controller":
        packages = packages + [{"Name": "perl-base", "Version": "5.40.1-6+deb13u1"}]
    return {
        "ArtifactName": ref,
        "Metadata": {"OS": {"Name": "13.8"}, "RepoDigests": [ref],
                     "ImageConfig": {"config": {"Entrypoint": entrypoint}}},
        "Results": [{
            "Class": "os-pkgs", "Type": "alpine" if target == "controller" else "debian",
            "Packages": packages,
        }],
    }


class SecurityImagesTest(unittest.TestCase):
    def setUp(self):
        self.reports = {
            "controller": report("controller", ["/usr/bin/dumb-init", "--"], [
                {"Name": "brotli-libs", "Version": "1.2.1", "Release": "r0"}]),
            "synapse": report("synapse", ["/start.py"], [
                {"Name": "libbrotli1", "Version": "1.1.0", "Release": "2+deb13u1"}]),
            "zookeeper": report("zookeeper", ["/opt/bitnami/scripts/zookeeper/entrypoint.sh"], [
                {"Name": "libc6"}]),
        }

    def test_scanned_digests_reach_workloads(self):
        settings = overlay(self.reports)
        with tempfile.NamedTemporaryFile(mode="w", suffix=".yaml") as file:
            yaml.safe_dump(settings, file)
            file.flush()
            docs = by_key(render("values-dev.yaml", file.name))
        for kind, workload, target in [
            ("Deployment", "ingress-nginx-controller", "controller"),
            ("Deployment", "matrix-synapse", "synapse"),
            ("StatefulSet", "caritas-zookeeper", "zookeeper"),
        ]:
            spec = docs[kind, workload]["spec"]["template"]["spec"]
            expected = self.reports[target]["ArtifactName"]
            self.assertEqual(spec["containers"][0]["image"], expected)
            if target == "zookeeper":
                self.assertEqual(spec["initContainers"][0]["image"], expected)

    def test_old_versions_fail_even_if_scan_omits_cves(self):
        for target, version in (("controller", "1.2.0-r0"), ("synapse", "1.1.0-2+b7")):
            package = self.reports[target]["Results"][0]["Packages"][0]
            package["Version"], package["Release"] = version.split("-")
            with self.assertRaises(ValueError):
                verify(target, self.reports[target])

    def test_unverified_digest_and_wrong_workload_fail(self):
        self.reports["synapse"]["Metadata"]["RepoDigests"] = []
        with self.assertRaises(ValueError):
            overlay(self.reports)
        with self.assertRaises(ValueError):
            verify("synapse", self.reports["zookeeper"])

    def test_default_registry_and_reported_cve(self):
        item = self.reports["synapse"]
        item["ArtifactName"] = "docker.io/test/synapse@sha256:" + "d" * 64
        item["Metadata"]["RepoDigests"] = [item["ArtifactName"].removeprefix("docker.io/")]
        self.assertEqual(overlay(self.reports)["matrix"]["image"], item["ArtifactName"])
        item["Results"][0]["Vulnerabilities"] = [
            {"PkgName": "libbrotli1", "VulnerabilityID": "CVE-2026-111497"}]
        with self.assertRaises(ValueError):
            overlay(self.reports)

    def test_reject_unsupported_base_old_perl_or_fixable_critical(self):
        item = self.reports["zookeeper"]
        item["Metadata"]["OS"]["Name"] = "11.8"
        with self.assertRaisesRegex(ValueError, "Debian 13"):
            verify("zookeeper", item)
        item["Metadata"]["OS"]["Name"] = "13.8"
        row = item["Results"][0]
        row["Packages"][-1]["Version"] = "5.40.1-6"
        with self.assertRaisesRegex(ValueError, "perl-base"):
            verify("zookeeper", item)
        row["Packages"][-1]["Version"] = "5.40.1-6+deb13u1"
        row["Vulnerabilities"] = [{"PkgName": "example", "Severity": "CRITICAL"}]
        verify("zookeeper", item)
        row["Vulnerabilities"][0]["FixedVersion"] = "1.2"
        with self.assertRaisesRegex(ValueError, "critical OS package"):
            verify("zookeeper", item)

    def test_removed_dependencies(self):
        for package in ("libnghttp2-14", "libbrotli1"):
            with self.assertRaises(ValueError):
                verify("zookeeper", report("zookeeper", ["/opt/bitnami/scripts/zookeeper/entrypoint.sh"],
                                           [{"Name": package}]))
        info = report("infisical", ["docker-entrypoint.sh"], [
            {"Name": "libbrotli1", "Version": "1.1.0-2+deb13u1"}])
        verify("infisical", info)
        info["Results"][0]["Packages"].append({"Name": "openssh-client"})
        with self.assertRaises(ValueError):
            verify("infisical", info)


if __name__ == "__main__":
    unittest.main()
