"""Generate an ORISO Helm overlay from the three scanned registry digests."""

import argparse
import json
from pathlib import Path
import re

import yaml

from check import verify


def scanned_image(target, report):
    verify(target, report)
    ref = report["ArtifactName"]
    if not re.fullmatch(r"[a-z0-9.-]+(:[0-9]+)?/[a-z0-9._/-]+@sha256:[a-f0-9]{64}", ref):
        raise ValueError(f"{target}: scan the registry/repository@sha256:... reference")
    # Docker strips its default registry from RepoDigests.
    recorded = report["Metadata"].get("RepoDigests", [])
    if ref not in recorded and not (
        ref.startswith("docker.io/") and ref.removeprefix("docker.io/") in recorded
    ):
        raise ValueError(f"{target}: requested digest missing from image metadata")
    return ref


def overlay(reports):
    images = {name: scanned_image(name, report) for name, report in reports.items()}
    registry, path = images["zookeeper"].split("/", 1)
    repository, digest = path.split("@")
    return {
        "nginxController": {"image": images["controller"]},
        "matrix": {"image": images["synapse"]},
        "signoz": {"clickhouse": {"zookeeper": {"image": {
            "registry": registry, "repository": repository, "digest": digest,
        }}}},
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reports", type=Path, help="directory with controller, synapse and zookeeper JSON reports")
    args = parser.parse_args()
    reports = {target: json.loads((args.reports / f"{target}.json").read_text())
               for target in ("controller", "synapse", "zookeeper")}
    print(yaml.safe_dump(overlay(reports), sort_keys=False), end="")
