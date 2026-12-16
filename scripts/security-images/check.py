"""Check the OS inventory in a Trivy JSON report for the six findings in #751."""

import argparse
import json
from pathlib import Path
import re
import subprocess


def verify(target, report):
    os_results = [row for row in report["Results"] if row.get("Class") == "os-pkgs"]
    if len(os_results) != 1 or not os_results[0].get("Packages"):
        raise ValueError("expected one OS inventory from trivy image --list-all-pkgs")
    result = os_results[0]
    expected = {"controller": "alpine", "synapse": "debian", "infisical": "debian", "zookeeper": "debian"}
    if result["Type"] != expected[target]:
        raise ValueError("unexpected base distribution")

    expected_entry = {
        "controller": ["/usr/bin/dumb-init", "--"],
        "synapse": ["/start.py"],
        "infisical": ["docker-entrypoint.sh"],
        "zookeeper": ["/opt/bitnami/scripts/zookeeper/entrypoint.sh"],
    }
    if report["Metadata"]["ImageConfig"]["config"]["Entrypoint"] != expected_entry[target]:
        raise ValueError(f"{target}: unexpected image entrypoint")

    packages = {p["Name"] for p in result["Packages"]}
    if target == "zookeeper":
        removed = {"libbrotli1", "libnghttp2-14"}
    elif target == "infisical":
        removed = {"openssh-client"}
    else:
        removed = set()
    if removed & packages:
        raise ValueError(f"still installed: {sorted(removed & packages)}")

    if target != "zookeeper":
        name = "brotli-libs" if target == "controller" else "libbrotli1"
        minimum = "1.2.1-r0" if target == "controller" else "1.1.0-2+deb13u1"
        if name not in packages:
            raise ValueError(f"missing {name} package evidence")
        for pkg in result["Packages"]:
            if pkg["Name"] == name:
                version = pkg["Version"]
                if pkg.get("Release"):
                    version += "-" + pkg["Release"]
                if target == "controller":
                    match = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)-r\d+", version)
                    valid = match and tuple(map(int, match.groups())) >= (1, 2, 1)
                else:
                    valid = subprocess.run(["dpkg", "--compare-versions", version, "ge", minimum]).returncode == 0
                if not valid:
                    raise ValueError(f"{name} {version} does not meet {minimum}")

    affected = {"brotli-libs", "libbrotli1"} | removed
    for finding in result.get("Vulnerabilities", []):
        if finding["PkgName"] in affected:
            raise ValueError(f'{finding["PkgName"]}: {finding["VulnerabilityID"]} still reported')


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target", choices=["controller", "synapse", "infisical", "zookeeper"])
    parser.add_argument("report", type=Path)
    args = parser.parse_args()
    verify(args.target, json.loads(args.report.read_text()))
    print(f"{args.target}: targeted package checks passed")
