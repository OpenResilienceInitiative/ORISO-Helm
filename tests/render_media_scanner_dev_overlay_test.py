#!/usr/bin/env python3
"""Render guard for the Dev media-scanner rollout (ORISO-Helm#305).

`values-dev.yaml` switches the fail-closed scanner on for Dev only. This guard
pins what that overlay must deliver and what it must not leak elsewhere:

  1. Dev renders the scanner, ClamAV only, with the request secret by reference.
  2. Dev keeps the fail-closed position: the direct-Synapse media route is closed
     and the Frontend is pointed at the scanner proxy.
  3. Dev's allowlist covers every attachment type the Frontend lets people send
     today (images, PDF, DOCX, voice), so enabling the scanner does not withhold
     product-supported files.
  4. Pre-Dev and Prod stay untouched: no scanner, no scanner URL.
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import yaml  # noqa: E402

from render_media_scanner_test import (  # noqa: E402
    CHART_DIR,
    build_minimal_chart,
    find,
    get,
    render,
)

DEV_VALUES = os.path.join(CHART_DIR, "values-dev.yaml")
PRE_DEV_VALUES = os.path.join(CHART_DIR, "values-pre-dev.yaml")
PROD_VALUES = os.path.join(CHART_DIR, "values-prod.yaml")

DEV_REQUEST_SECRET = "media-scanner-request-secret"

# What the Frontend accepts as an attachment today, as the scanner's libmagic
# detection reports it. A WebM voice note without a video track is commonly
# detected as video/webm, so both spellings are allowed.
DEV_ALLOWED_MIME_TYPES = {
    "image/jpeg",
    "image/png",
    "image/webp",
    "image/gif",
    "application/pdf",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "audio/webm",
    "video/webm",
}


def scanner_config(documents: list[dict]) -> dict:
    configmap = get(documents, "ConfigMap", "media-scanner-config")
    return yaml.safe_load(configmap["data"]["config.yaml"])


def assert_dev_enables_clamav_only(chart: str) -> None:
    documents = render(chart, DEV_VALUES)

    deployment = get(documents, "Deployment", "media-scanner")
    containers = {c["name"]: c for c in deployment["spec"]["template"]["spec"]["containers"]}
    assert "clamav" in containers, "Dev scanner must run its ClamAV sidecar"

    volumes = {v["name"]: v for v in deployment["spec"]["template"]["spec"]["volumes"]}
    assert volumes["request-secret"]["secret"]["secretName"] == DEV_REQUEST_SECRET, (
        "Dev must reference the request secret Hassan provisions, by name"
    )
    assert "ai-api-key" not in volumes, "Dev must stay ClamAV-only (no AI check, Admin#734)"
    for document in documents:
        assert document.get("kind") != "Secret", "the chart must not render secrets itself"

    get(documents, "Service", "media-scanner")
    get(documents, "Ingress", "media-scanner-ingress")


def assert_dev_stays_fail_closed(chart: str) -> None:
    documents = render(chart, DEV_VALUES)
    assert find(documents, "Ingress", "media-scanner-direct-media-block-ingress") is not None, (
        "Dev must close the direct-Synapse media route (ADR-019 fail-closed)"
    )
    frontend = get(documents, "ConfigMap", "frontend-configmap")
    assert frontend["data"]["VITE_MEDIA_SCANNER_URL"].endswith("/_matrix/media_proxy/unstable"), (
        "the Dev Frontend must be pointed at the scanner proxy"
    )


def assert_dev_allowlist_covers_supported_attachments(chart: str) -> None:
    allowed = set(scanner_config(render(chart, DEV_VALUES))["scan"]["allowed_mimetypes"])
    missing = DEV_ALLOWED_MIME_TYPES - allowed
    assert not missing, "Dev allowlist withholds supported attachments: %s" % sorted(missing)
    unexpected = allowed - DEV_ALLOWED_MIME_TYPES
    assert not unexpected, "Dev allowlist grew beyond the approved set: %s" % sorted(unexpected)


def assert_other_environments_untouched(chart: str) -> None:
    for overlay in (PRE_DEV_VALUES, PROD_VALUES):
        documents = render(chart, overlay)
        name = os.path.basename(overlay)
        assert find(documents, "Deployment", "media-scanner") is None, (
            "%s must not deploy the scanner" % name
        )
        frontend = get(documents, "ConfigMap", "frontend-configmap")
        assert frontend["data"]["VITE_MEDIA_SCANNER_URL"] == "", (
            "%s must not point clients at a scanner" % name
        )


def main() -> None:
    temporary_directory = tempfile.mkdtemp(prefix="media-scanner-dev-render-")
    try:
        chart = os.path.join(temporary_directory, "chart")
        build_minimal_chart(chart)

        assert_dev_enables_clamav_only(chart)
        assert_dev_stays_fail_closed(chart)
        assert_dev_allowlist_covers_supported_attachments(chart)
        assert_other_environments_untouched(chart)
    finally:
        shutil.rmtree(temporary_directory, ignore_errors=True)

    print("media scanner Dev overlay render guard: OK")


if __name__ == "__main__":
    try:
        main()
    except AssertionError as error:
        print("media scanner Dev overlay render guard: FAIL\n%s" % error, file=sys.stderr)
        sys.exit(1)
