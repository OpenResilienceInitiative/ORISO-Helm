#!/usr/bin/env python3
"""Render guard for the fail-closed media scanner (epic ORISO-Admin#366, #283).

Four promises are asserted here, because each of them is easy to break by
accident and expensive to notice in production:

  1. Off by default — an untouched chart deploys nothing and changes no client.
  2. Pinned by digest — nothing in the media path floats on a rebuilt tag.
  3. Secrets by reference — the chart never renders a key out of a values file,
     and refuses to render at all when one is missing.
  4. Fail-closed routing — downloads go to the scanner, the unscanned route is
     closed, and the AI check cannot be switched on without a recorded
     sub-processor agreement.

The AI path (ORISO-Frontend#2976) is a second scanner beside the virus-only
base path. Its scripts are extracted from the rendered ConfigMap and run here
against a fake clamd and a fake vision provider, so the exit codes and the
verdict words are proven, not just rendered.
"""

from __future__ import annotations

import base64
import fcntl
import http.client
import http.server
import importlib.util
import json
import os
import re
import shutil
import socket
import socketserver
import struct
import subprocess
import sys
import tempfile
import threading
import time

import zlib

import yaml

CHART_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TEMPLATES = [
    "templates/_helpers.tpl",
    "templates/frontend/frontend-configmap.yaml",
    "templates/media-scanner/media-scanner-configmap.yaml",
    "templates/media-scanner/media-scanner-deployment.yaml",
    "templates/media-scanner/media-scanner-service.yaml",
    "templates/media-scanner/media-scanner-ingress.yaml",
    "templates/media-scanner/media-scanner-direct-media-block-ingress.yaml",
    "templates/media-scanner/_media-scanner.tpl",
    "templates/media-scanner/media-scanner-ai-configmap.yaml",
    "templates/media-scanner/media-scanner-ai-deployment.yaml",
    "templates/media-scanner/media-scanner-ai-service.yaml",
    "templates/media-scanner/media-scanner-ai-ingress.yaml",
]
AI_OBJECTS = [
    ("Deployment", "media-scanner-ai"),
    ("Service", "media-scanner-ai"),
    ("ConfigMap", "media-scanner-ai-config"),
    ("Ingress", "media-scanner-ai-ingress"),
]
AI_URL_KEYS = ("VITE_MEDIA_SCANNER_AI_URL", "VITE_MEDIA_SCANNER_AI_VERDICT_URL")
PRIVATE = b"GPS 52.5200 N 13.4050 E"  # stands in for EXIF, XMP and comments


def png_chunk(kind: bytes, data: bytes) -> bytes:
    return struct.pack("!L", len(data)) + kind + data + struct.pack("!L", zlib.crc32(kind + data))


def png(*extra: bytes, header: tuple = (1, 1, 8, 0, 0, 0, 0), packed: bytes = zlib.compress(b"\0\x80")) -> bytes:
    """A 1x1 PNG with `extra` chunks before its pixels."""
    return b"".join((
        b"\x89PNG\r\n\x1a\n",
        png_chunk(b"IHDR", struct.pack("!LLBBBBB", *header)),
        *extra,
        png_chunk(b"IDAT", packed),
        png_chunk(b"IEND", b""),
    ))


def jpeg_segment(marker: int, data: bytes) -> bytes:
    return bytes((0xFF, marker)) + struct.pack("!H", len(data) + 2) + data


# Structure only: a frame header, then two scans with stuffed and restart
# markers inside, as a progressive photo has them.
JPEG_BODY = b"".join((
    jpeg_segment(0xEE, b"Adobe\0\x64\0\0\0\0\x01"),
    jpeg_segment(0xDB, b"\0" + b"\x10" * 64),
    jpeg_segment(0xC2, b"\x08\0\x01\0\x01\x01\x01\x11\0"),
    jpeg_segment(0xDA, b"\x01\x01\0\0\0\0"), b"\x12\xff\x00\x34\xff\xd0\x56",
    jpeg_segment(0xDA, b"\x01\x01\0\x01\x05\0"), b"\x78\xff\x00",
    b"\xff\xd9",
))


def gif(frames: int, *extensions: bytes) -> bytes:
    frame = b"\x2c" + struct.pack("<HHHHB", 0, 0, 1, 1, 0) + b"\x02\x02\x44\x01\0"
    return b"GIF89a" + struct.pack("<HHBBB", 1, 1, 0x80, 0, 0) + b"\0" * 6 + b"".join(extensions) + frame * frames + b";"


def gif_extension(label: int, data: bytes) -> bytes:
    return bytes((0x21, label, len(data))) + data + b"\0"


def webp(flags: int, *chunks: tuple[bytes, bytes]) -> bytes:
    body = b"WEBP"
    for kind, data in ((b"VP8X", bytes((flags,)) + b"\0" * 9), *chunks):
        body += kind + struct.pack("<L", len(data)) + data + b"\0" * (len(data) % 2)
    return b"RIFF" + struct.pack("<L", len(body)) + body


PNG = png()
# format: (what a phone or an editor writes, the same picture without the rest)
PRIVATE_PICTURES = {
    "jpeg": (
        b"\xff\xd8" + jpeg_segment(0xE0, b"JFIF\0" + PRIVATE) + jpeg_segment(0xE1, b"Exif\0\0" + PRIVATE)
        + jpeg_segment(0xFE, PRIVATE) + JPEG_BODY + b"motion photo " + PRIVATE,
        b"\xff\xd8" + JPEG_BODY,
    ),
    "png": (
        png(png_chunk(b"eXIf", PRIVATE), png_chunk(b"tEXt", b"Location\0" + PRIVATE), png_chunk(b"iTXt", PRIVATE)) + PRIVATE,
        PNG,
    ),
    "gif": (
        gif(1, gif_extension(0xFE, PRIVATE), gif_extension(0xF9, b"\0\0\0\0"), gif_extension(0xFF, b"XMP DataXMP" + PRIVATE)) + PRIVATE,
        gif(1, gif_extension(0xF9, b"\0\0\0\0")),
    ),
    "webp": (
        webp(0x2C, (b"ICCP", PRIVATE), (b"VP8L", b"pixel"), (b"EXIF", PRIVATE), (b"XMP ", PRIVATE)) + PRIVATE,
        webp(0x00, (b"VP8L", b"pixel")),
    ),
}
# Nothing here may ever count as clean: the model never saw it, or not all of it.
NOT_JUDGED = {
    "pdf": b"%PDF-1.4 hello",
    "heic": b"\0\0\0\x18ftypheic\0\0\0\0mif1heic",
    "avif": b"\0\0\0\x18ftypavif\0\0\0\0mif1avif",
    "bmp": b"BM" + b"\0" * 60,
    "tiff": b"II*\0" + b"\0" * 60,
    "svg": b"<svg xmlns='http://www.w3.org/2000/svg'/>",
    "broken_png": b"\x89PNG\r\n\x1a\n" + b"\0" * 32,
    "png_not_zlib": png(packed=b"not-zlib"),
    "png_no_data": png(packed=b""),
    "png_too_few_rows": png(header=(1, 2, 8, 0, 0, 0, 0)),
    "png_too_much_data": png(packed=zlib.compress(b"\0\x80" + PRIVATE)),
    "png_data_after_pixels": png(packed=zlib.compress(b"\0\x80") + PRIVATE),
    "png_cut_off_stream": png(packed=zlib.compress(b"\0\x80")[:-5]),
    "png_unknown_format": png(header=(1, 1, 8, 5, 0, 0, 0)),
    "png_no_width": png(header=(0, 1, 8, 0, 0, 0, 0)),
    "png_huge": png(header=(2 ** 31 - 1, 2 ** 31 - 1, 8, 0, 0, 0, 0)),
    "cut_off_jpeg": b"\xff\xd8" + JPEG_BODY[:-6],
    "cut_off_webp": webp(0, (b"VP8L", b"pixel"))[:-4],
    "cut_off_gif": gif(1)[:-3],
    "animated_gif": gif(2),
    "animated_png": png(png_chunk(b"acTL", struct.pack("!LL", 2, 0))),
    "animated_webp": webp(0x02, (b"ANIM", b"\0" * 6), (b"ANMF", b"\0" * 24)),
}
FIXTURES = os.path.join(CHART_DIR, "tests", "fixtures")
CLAMAV_VALUES = os.path.join(FIXTURES, "values-media-scanner-clamav.yaml")
AI_VALUES = os.path.join(FIXTURES, "values-media-scanner-ai.yaml")


def build_minimal_chart(destination: str) -> None:
    os.makedirs(os.path.join(destination, "templates"))
    with open(os.path.join(destination, "Chart.yaml"), "w", encoding="utf-8") as chart:
        chart.write("apiVersion: v2\nname: media-scanner\nversion: 0.0.0\nappVersion: 0.0.0\n")
    shutil.copyfile(
        os.path.join(CHART_DIR, "values.yaml.default"),
        os.path.join(destination, "values.yaml"),
    )
    for relative_path in TEMPLATES:
        target = os.path.join(destination, relative_path)
        os.makedirs(os.path.dirname(target), exist_ok=True)
        shutil.copyfile(os.path.join(CHART_DIR, relative_path), target)


def helm_template(chart: str, *values: str) -> subprocess.CompletedProcess:
    if shutil.which("helm") is None:
        raise AssertionError("helm is required to run this guard")
    command = ["helm", "template", "media-scanner", chart]
    for values_file in values:
        command.extend(["-f", values_file])
    return subprocess.run(command, capture_output=True, text=True, check=False)


def render(chart: str, *values: str) -> list[dict]:
    result = helm_template(chart, *values)
    if result.returncode:
        raise AssertionError(result.stderr)
    return [document for document in yaml.safe_load_all(result.stdout) if document]


def render_error(chart: str, *values: str) -> str:
    result = helm_template(chart, *values)
    if not result.returncode:
        raise AssertionError("expected the render to fail, but it succeeded")
    return result.stderr


def find(documents: list[dict], kind: str, name: str) -> dict | None:
    for document in documents:
        if document.get("kind") == kind and document.get("metadata", {}).get("name") == name:
            return document
    return None


def get(documents: list[dict], kind: str, name: str) -> dict:
    document = find(documents, kind, name)
    assert document is not None, "missing %s/%s" % (kind, name)
    return document


def write_values(directory: str, name: str, body: str) -> str:
    path = os.path.join(directory, name)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(body)
    return path


def assert_off_by_default(chart: str) -> None:
    documents = render(chart)

    for kind, name in [
        ("Deployment", "media-scanner"),
        ("Service", "media-scanner"),
        ("ConfigMap", "media-scanner-config"),
        ("Ingress", "media-scanner-ingress"),
        ("Ingress", "media-scanner-direct-media-block-ingress"),
    ]:
        assert find(documents, kind, name) is None, "%s/%s renders without opt-in" % (kind, name)

    for kind, name in AI_OBJECTS:
        assert find(documents, kind, name) is None, "%s/%s renders without opt-in" % (kind, name)

    frontend = get(documents, "ConfigMap", "frontend-configmap")
    assert frontend["data"]["VITE_MEDIA_SCANNER_URL"] == "", (
        "clients must not be pointed at a scanner that is not deployed"
    )
    for key in AI_URL_KEYS:
        assert frontend["data"][key] == "", "%s must be empty without the AI path" % key
    assert frontend["data"]["VITE_MEDIA_SCANNER_IMAGE_CHECK"] == "false"


def assert_images_pinned(deployment: dict) -> None:
    containers = deployment["spec"]["template"]["spec"]["containers"]
    assert len(containers) == 2, "expected the scanner plus its ClamAV sidecar"
    for container in containers:
        image = container["image"]
        assert "@sha256:" in image, "%s is not pinned by digest: %s" % (container["name"], image)
        assert ":latest" not in image, "%s floats on latest: %s" % (container["name"], image)


def assert_clamav_runs_unprivileged(deployment: dict) -> None:
    # The official image's /init entrypoint expects root and crashes under the
    # pod's runAsUser; per ClamAV's docs, non-root pods must run the image's
    # clamav user (100:101) through /init-unprivileged. Anything else leaves
    # the sidecar in CrashLoopBackOff and every download failing closed.
    containers = deployment["spec"]["template"]["spec"]["containers"]
    clamav = next(container for container in containers if container["name"] == "clamav")
    *launcher, script = clamav["command"]
    assert launcher == ["/sbin/tini", "--", "/bin/sh", "-ec"]
    assert script.endswith("exec /init-unprivileged"), (
        "clamav must boot via /init-unprivileged, its default /init requires root"
    )
    # clamd misses an update that lands while it loads, so the update must
    # finish first, within a time limit and without blocking the start (#785).
    update = script.index("timeout 60 freshclam ")
    assert update < script.index("||", update) < script.index("exec /init-unprivileged")
    assert clamav["securityContext"]["runAsUser"] == 100
    assert clamav["securityContext"]["runAsGroup"] == 101
    # The signature DB is baked into the image at /var/lib/clamav; a volume
    # there would shadow it and tie pod start-up to database.clamav.net.
    assert not clamav.get("volumeMounts"), (
        "clamav must not mount volumes over the image's baked-in signature DB"
    )
    # /init-unprivileged keeps the container alive after clamd dies; without
    # a liveness probe nothing restarts it and every download stays blocked.
    port = clamav["ports"][0]["containerPort"]
    for probe in ("startupProbe", "livenessProbe"):
        assert clamav.get(probe, {}).get("tcpSocket", {}).get("port") == port, (
            "clamav needs a %s on its clamd port" % probe
        )
    startup = clamav["startupProbe"]
    # Time of the last allowed failure: the first probe runs after the initial
    # delay, so N failures span initialDelay + period * (N - 1) seconds.
    last_failure = startup.get("initialDelaySeconds", 0) + startup.get("periodSeconds", 10) * (
        startup.get("failureThreshold", 3) - 1)
    assert last_failure >= 240, (
        "the clamav startup probe must allow the signature load (minutes)"
    )


def assert_scanner_entrypoint_replaced(deployment: dict) -> None:
    # The pinned image's ENTRYPOINT ends in `-c /data/config.yaml`; `args`
    # alone append a second `-c`, argparse opens the missing /data file and the
    # scanner never starts (ORISO-Helm#672). The command must replace it.
    containers = deployment["spec"]["template"]["spec"]["containers"]
    scanner = next(container for container in containers if container["name"] == "content-scanner")
    assert scanner.get("command") == ["python", "-m", "matrix_content_scanner.mcs"], (
        "content-scanner must replace the image entrypoint, or it reads /data/config.yaml"
    )
    assert scanner["args"] == ["-c", "/config/config.yaml"]


def assert_secrets_by_reference(documents: list[dict], deployment: dict) -> None:
    # The chart must never materialise a secret of its own from values.
    for document in documents:
        assert document.get("kind") != "Secret", "the chart must not render secrets itself"

    volumes = {volume["name"]: volume for volume in deployment["spec"]["template"]["spec"]["volumes"]}
    assert volumes["request-secret"]["secret"]["secretName"] == "media-scanner-request-secret"


def assert_clamav_only(chart: str) -> None:
    documents = render(chart, CLAMAV_VALUES)

    deployment = get(documents, "Deployment", "media-scanner")
    assert_images_pinned(deployment)
    assert_clamav_runs_unprivileged(deployment)
    assert_scanner_entrypoint_replaced(deployment)
    assert_secrets_by_reference(documents, deployment)

    config_map = get(documents, "ConfigMap", "media-scanner-config")
    config = yaml.safe_load(config_map["data"]["config.yaml"])
    # Schema of the pinned release, not of an older one.
    assert config["web"]["port"] == 8080, "config must use the `web` section, not the retired `server`"
    assert config["crypto"]["request_secret_path"] == "/crypto/request-secret"
    assert config["scan"]["script"] == "/scripts/scan.py"
    assert config["download"]["base_homeserver_url"] == "http://matrix-synapse:8008"
    # A check that could not run must never be remembered as a verdict.
    assert config["result_cache"]["exit_codes_to_ignore"] == [2]

    scan_script = config_map["data"]["scan.py"]
    assert "zINSTREAM" in scan_script, "the scan must actually talk to clamd"
    assert_virus_only(config_map)
    for kind, name in AI_OBJECTS:
        assert find(documents, kind, name) is None, "%s/%s renders with the AI check off" % (kind, name)

    # Downloads reach the scanner, not Synapse.
    ingress = get(documents, "Ingress", "media-scanner-ingress")
    paths = ingress["spec"]["rules"][0]["http"]["paths"]
    assert [path["path"] for path in paths] == ["/_matrix/media_proxy"]
    assert paths[0]["backend"]["service"]["name"] == "media-scanner"

    # And the unscanned route is closed by default.
    blocker = get(documents, "Ingress", "media-scanner-direct-media-block-ingress")
    blocked = blocker["spec"]["rules"][0]["http"]["paths"]
    expected_paths = {
        f"{prefix}/{operation}"
        for prefix in (
            "/_matrix/media/v3",
            "/_matrix/media/r0",
            "/_matrix/media/v1",
            "/_matrix/client/v1/media",
        )
        for operation in ("download", "thumbnail")
    }
    assert len(blocked) == len(expected_paths)
    assert {path["path"] for path in blocked} == expected_paths
    for path in blocked:
        assert path["pathType"] == "Prefix"
        assert path["backend"]["service"] == {"name": "media-scanner", "port": {"number": 8080}}

    annotations = blocker["metadata"]["annotations"]
    assert annotations.get("nginx.ingress.kubernetes.io/denylist-source-range") == "0.0.0.0/0,::/0", (
        "direct retrieval must be denied on IPv4 and IPv6 by the ingress controller"
    )
    assert "nginx.ingress.kubernetes.io/configuration-snippet" not in annotations

    frontend = get(documents, "ConfigMap", "frontend-configmap")
    assert (
        frontend["data"]["VITE_MEDIA_SCANNER_URL"]
        == "https://pre-dev.oriso.internal/_matrix/media_proxy/unstable"
    )
    for key in AI_URL_KEYS:
        assert frontend["data"][key] == "", "%s must be empty without the AI path" % key
    assert frontend["data"]["VITE_MEDIA_SCANNER_IMAGE_CHECK"] == "false"


def assert_virus_only(config_map: dict) -> None:
    """The base path never runs, mounts or ships the AI check."""
    scan_script = config_map["data"]["scan.py"]
    assert "ai-check" not in scan_script, "the base scanner must stay virus-only"
    assert "/verdicts" not in scan_script, "the base scanner records no verdicts"
    assert "ai-check.py" not in config_map["data"], "the base ConfigMap must not ship the AI check"


def assert_missing_request_secret_refuses(chart: str, scratch: str) -> None:
    values = write_values(
        scratch,
        "no-request-secret.yaml",
        "mediaScanner:\n  enabled: true\n",
    )
    error = render_error(chart, values)
    assert "requestSecret.existingSecret" in error, error


def ai_values(ai_check: str = "    subProcessorAgreementSigned: true\n", scanner: str = "") -> str:
    return (
        "mediaScanner:\n"
        "  enabled: true\n"
        "  requestSecret:\n"
        "    existingSecret: media-scanner-request-secret\n"
        "%s"
        "  aiCheck:\n"
        "    enabled: true\n"
        "    existingSecret: media-scanner-ai-key\n"
        "%s" % (scanner, ai_check)
    )


def assert_ai_settings(chart: str, scratch: str) -> None:
    # The verdict sidecar reads the cache TTL too; a value it can not read
    # must fail here and not as a pod that never becomes ready.
    for index, ttl in enumerate(("1 hour", "soon", "1.5h", "-1h", "")):
        values = write_values(scratch, "ttl-bad-%d.yaml" % index, ai_values(
            scanner="  resultCache:\n    ttl: %s\n" % json.dumps(ttl)))
        error = render_error(chart, values)
        assert "resultCache.ttl" in error, "ttl %r: %s" % (ttl, error)
    for index, (ttl, argument) in enumerate((('"90m"', "90m"), ('"250ms"', "250ms"), ("3600", "3600"), ('"2d"', "2d"))):
        values = write_values(scratch, "ttl-good-%d.yaml" % index, ai_values(
            scanner="  resultCache:\n    ttl: %s\n" % ttl))
        verdict = containers_by_name(get(render(chart, values), "Deployment", "media-scanner-ai"))["verdict-server"]
        assert verdict["args"][-2:] == ["--ttl", argument]
    # The base path has no sidecar; the scanner itself reads more spellings.
    base = write_values(scratch, "ttl-base.yaml",
                        "mediaScanner:\n  enabled: true\n  requestSecret:\n    existingSecret: s\n"
                        "  resultCache:\n    ttl: 1 hour\n")
    assert get(render(chart, base), "Deployment", "media-scanner")

    # Verdicts outlive the pod only where the operator names a volume.
    values = write_values(scratch, "verdict-claim.yaml", ai_values(
        "    subProcessorAgreementSigned: true\n    verdictClaim: media-scanner-ai-verdicts\n"))
    pod = get(render(chart, values), "Deployment", "media-scanner-ai")["spec"]["template"]["spec"]
    volumes = {volume["name"]: volume for volume in pod["volumes"]}
    assert volumes["verdicts"] == {
        "name": "verdicts", "persistentVolumeClaim": {"claimName": "media-scanner-ai-verdicts"},
    }


def assert_ai_gate(chart: str, scratch: str) -> None:
    unsigned = write_values(
        scratch,
        "ai-unsigned.yaml",
        "mediaScanner:\n"
        "  enabled: true\n"
        "  requestSecret:\n"
        "    existingSecret: media-scanner-request-secret\n"
        "  aiCheck:\n"
        "    enabled: true\n"
        "    existingSecret: media-scanner-ai-key\n",
    )
    error = render_error(chart, unsigned)
    assert "subProcessorAgreementSigned" in error, error

    keyless = write_values(
        scratch,
        "ai-keyless.yaml",
        "mediaScanner:\n"
        "  enabled: true\n"
        "  requestSecret:\n"
        "    existingSecret: media-scanner-request-secret\n"
        "  aiCheck:\n"
        "    enabled: true\n"
        "    subProcessorAgreementSigned: true\n",
    )
    error = render_error(chart, keyless)
    assert "aiCheck.existingSecret" in error, error

    # The agreement is a yes or no, not any non-empty text ("false" is one).
    signed_as = []
    for index, value in enumerate(('"false"', '"true"', "1", '"pending"')):
        signed_as.append(write_values(scratch, "ai-signed-%d.yaml" % index, ai_values(
            "    subProcessorAgreementSigned: %s\n" % value)))
        error = render_error(chart, signed_as[-1])
        assert "subProcessorAgreementSigned" in error, error

    # A gate that fails must also keep the AI path from rendering at all.
    for values in (unsigned, keyless, *signed_as):
        assert "media-scanner-ai" not in helm_template(chart, values).stdout


def containers_by_name(deployment: dict) -> dict:
    return {container["name"]: container for container in deployment["spec"]["template"]["spec"]["containers"]}


def assert_ai_path(chart: str) -> None:
    documents = render(chart, AI_VALUES)

    # The base path stays virus-only even with the AI check switched on.
    assert_virus_only(get(documents, "ConfigMap", "media-scanner-config"))
    base = get(documents, "Deployment", "media-scanner")
    base_volumes = {volume["name"] for volume in base["spec"]["template"]["spec"]["volumes"]}
    assert "ai-secret" not in base_volumes and "verdicts" not in base_volumes
    assert set(containers_by_name(base)) == {"content-scanner", "clamav"}

    deployment = get(documents, "Deployment", "media-scanner-ai")
    assert deployment["spec"]["selector"]["matchLabels"] == {"app": "media-scanner-ai"}
    assert_clamav_runs_unprivileged(deployment)
    assert_scanner_entrypoint_replaced(deployment)
    assert_secrets_by_reference(documents, deployment)
    containers = containers_by_name(deployment)
    assert set(containers) == {"content-scanner", "clamav", "verdict-server"}
    for container in containers.values():
        assert "@sha256:" in container["image"], "%s is not pinned by digest" % container["name"]

    pod = deployment["spec"]["template"]["spec"]
    assert pod["securityContext"]["runAsNonRoot"] is True
    volumes = {volume["name"]: volume for volume in pod["volumes"]}
    assert volumes["ai-secret"]["secret"]["secretName"] == "media-scanner-ai-key"
    assert "emptyDir" in volumes["verdicts"], "verdicts must live in a pod-local emptyDir"
    assert volumes["scripts"]["configMap"]["name"] == "media-scanner-ai-config"

    scanner = containers["content-scanner"]
    assert {"name": "verdicts", "mountPath": "/verdicts"} in scanner["volumeMounts"]

    verdict = containers["verdict-server"]
    assert verdict["image"] == containers["content-scanner"]["image"], "reuse the pinned scanner image"
    assert verdict["command"] == ["python", "/scripts/verdict-server.py"]
    assert verdict["args"] == ["--directory", "/verdicts", "--port", "8081", "--ttl", "1h"]
    assert verdict["securityContext"]["readOnlyRootFilesystem"] is True
    assert verdict["securityContext"]["allowPrivilegeEscalation"] is False
    assert verdict["securityContext"]["capabilities"]["drop"] == ["ALL"]
    for probe in ("readinessProbe", "livenessProbe"):
        assert verdict[probe]["httpGet"] == {"path": "/healthz", "port": 8081}
    assert verdict["resources"]["limits"]["memory"] and verdict["resources"]["requests"]["cpu"]
    mounts = {mount["name"]: mount for mount in verdict["volumeMounts"]}
    assert set(mounts) == {"verdict-script", "verdicts"}, "the sidecar must not see the API key"

    config_map = get(documents, "ConfigMap", "media-scanner-ai-config")
    config = yaml.safe_load(config_map["data"]["config.yaml"])
    assert config["result_cache"]["exit_codes_to_ignore"] == [2], "only failed checks stay uncached"
    assert config["scan"]["temp_directory"] == "/tmp/mcs"
    assert "/scripts/ai-check.py" in config_map["data"]["scan.py"], "the AI path must run the AI check"
    ai_check = config_map["data"]["ai-check.py"]
    assert "UNSURE" in ai_check
    # Mistral retired pixtral-12b-2409 on 31 Dec 2025 and names Ministral 3 14B
    # as its replacement; a retired model answers no request.
    assert 'MODEL = "ministral-14b-2512"' in ai_check, "the default model must not be a retired one"

    service = get(documents, "Service", "media-scanner-ai")
    assert service["spec"]["selector"] == {"app": "media-scanner-ai"}
    assert {(port["port"], str(port["targetPort"])) for port in service["spec"]["ports"]} == {
        (8080, "8080"), (8081, "verdict"),
    }

    ingress = get(documents, "Ingress", "media-scanner-ai-ingress")
    annotations = ingress["metadata"]["annotations"]
    assert annotations["nginx.ingress.kubernetes.io/rewrite-target"] == "/$1"
    assert annotations["nginx.ingress.kubernetes.io/use-regex"] == "true"
    assert not any(name.endswith("-snippet") for name in annotations)
    assert ingress["spec"]["ingressClassName"] == "nginx"
    paths = [path["path"] for path in ingress["spec"]["rules"][0]["http"]["paths"]]
    # Only the two calls the client makes reach the AI scanner. The unsealed
    # and the scan-only ones would let anybody who knows a media id send it to
    # the provider. NGINX matches a regex path case-insensitively from the start.
    scanner_api = "/_media_ai/_matrix/media_proxy/unstable/"
    for call, reachable in (
        ("public_key", True), ("download_encrypted", True),
        ("download/matrix.test/abc", False), ("thumbnail/matrix.test/abc", False),
        ("scan/matrix.test/abc", False), ("scan_encrypted", False),
        ("download_encrypted/x", False), ("download_encryptedx", False), ("public_key/../scan_encrypted", False), ("", False),
    ):
        matched = any(re.match(path, scanner_api + call, re.IGNORECASE) for path in paths)
        assert matched == reachable, "AI edge route for %r: %s" % (call, matched)
    routes = {
        path["path"]: (path["backend"]["service"]["name"], path["backend"]["service"]["port"]["number"])
        for path in ingress["spec"]["rules"][0]["http"]["paths"]
    }
    assert routes == {
        "/_media_ai/(_matrix/media_proxy/unstable/(public_key|download_encrypted))$": ("media-scanner-ai", 8080),
        "/_media_ai/(verdict/.*)": ("media-scanner-ai", 8081),
    }

    # The direct Synapse route stays closed and the base route unchanged.
    blocker = get(documents, "Ingress", "media-scanner-direct-media-block-ingress")
    assert len(blocker["spec"]["rules"][0]["http"]["paths"]) == 8
    assert [path["path"] for path in get(documents, "Ingress", "media-scanner-ingress")["spec"]["rules"][0]["http"]["paths"]] == ["/_matrix/media_proxy"]

    frontend = get(documents, "ConfigMap", "frontend-configmap")["data"]
    assert frontend["VITE_MEDIA_SCANNER_URL"] == "https://pre-dev.oriso.internal/_matrix/media_proxy/unstable"
    assert frontend["VITE_MEDIA_SCANNER_AI_URL"] == "https://pre-dev.oriso.internal/_media_ai/_matrix/media_proxy/unstable"
    assert frontend["VITE_MEDIA_SCANNER_AI_VERDICT_URL"] == "https://pre-dev.oriso.internal/_media_ai/verdict"
    assert frontend["VITE_MEDIA_SCANNER_IMAGE_CHECK"] == "false", "the base scanner is virus-only"


# --- Runtime checks of the rendered scripts ---------------------------------


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def substitute(source: str, replacements: dict) -> str:
    for old, new in replacements.items():
        assert source.count(old) == 1, "expected exactly one %r in the rendered script" % old
        source = source.replace(old, new)
    return source


class FakeClamd(socketserver.ThreadingTCPServer):
    """Speaks clamd's INSTREAM protocol and answers `reply`."""

    allow_reuse_address = True
    daemon_threads = True

    def __init__(self):
        self.reply = b"stream: OK\0"

        class Handler(socketserver.BaseRequestHandler):
            def handle(inner):
                stream = inner.request.makefile("rb")
                assert stream.read(10) == b"zINSTREAM\0"
                while True:
                    (length,) = struct.unpack("!L", stream.read(4))
                    if not length:
                        break
                    stream.read(length)
                inner.request.sendall(self.reply)

        super().__init__(("127.0.0.1", 0), Handler)


class FakeProvider(http.server.ThreadingHTTPServer):
    """A vision provider whose answer the test sets per case."""

    daemon_threads = True

    def __init__(self):
        self.status = 200
        self.answer = "SAFE"
        self.raw = None
        self.cut_off = False
        self.requests = []
        self.headers = []
        provider = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(inner):
                provider.headers.append(dict(inner.headers.items()))
                provider.requests.append(inner.rfile.read(int(inner.headers["Content-Length"])))
                body = provider.raw if provider.raw is not None else json.dumps(
                    {"choices": [{"message": {"content": provider.answer}}]}).encode()
                inner.send_response(provider.status)
                inner.send_header("Content-Length", str(len(body) + (100 if provider.cut_off else 0)))
                inner.end_headers()
                inner.wfile.write(body)

            def log_message(inner, *args):
                pass

        super().__init__(("127.0.0.1", 0), Handler)


def serve(server) -> None:
    threading.Thread(target=server.serve_forever, daemon=True).start()


def run_script(script: str, argument: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, script, argument], capture_output=True, text=True, timeout=60)


def write_file(path: str, payload: bytes) -> str:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as handle:
        handle.write(payload)
    return path


def assert_scripts_behave(chart: str, scratch: str) -> None:
    clamd = FakeClamd()
    provider = FakeProvider()
    serve(clamd)
    serve(provider)
    try:
        values = write_values(
            scratch,
            "ai-runtime.yaml",
            "global:\n  domainName: pre-dev.oriso.internal\n"
            "mediaScanner:\n"
            "  enabled: true\n"
            "  requestSecret:\n"
            "    existingSecret: media-scanner-request-secret\n"
            "  aiCheck:\n"
            "    enabled: true\n"
            "    subProcessorAgreementSigned: true\n"
            "    existingSecret: media-scanner-ai-key\n"
            "    timeoutSeconds: 5\n"
            "    endpoint: http://127.0.0.1:%d/v1/chat/completions\n" % provider.server_address[1],
        )
        documents = render(chart, values)
        ai_data = get(documents, "ConfigMap", "media-scanner-ai-config")["data"]
        base_data = get(documents, "ConfigMap", "media-scanner-config")["data"]

        root = os.path.join(scratch, "runtime")
        scripts = os.path.join(root, "scripts")
        media_root = os.path.join(root, "mcs")
        verdicts = os.path.join(root, "verdicts")
        os.makedirs(scripts)
        os.makedirs(verdicts)
        key_path = write_file(os.path.join(root, "secrets", "api-key"), b"test-key\n")
        ai_check = os.path.join(scripts, "ai-check.py")
        with open(ai_check, "w", encoding="utf-8") as handle:
            handle.write(substitute(ai_data["ai-check.py"], {'"/secrets/api-key"': repr(key_path)}))
        clamd_port = "CLAMD_PORT = %d" % clamd.server_address[1]
        ai_scan = os.path.join(scripts, "scan-ai.py")
        with open(ai_scan, "w", encoding="utf-8") as handle:
            handle.write(substitute(ai_data["scan.py"], {
                "CLAMD_PORT = 3310": clamd_port,
                '"/scripts/ai-check.py"': repr(ai_check),
                'MEDIA_ROOT = "/tmp/mcs"': "MEDIA_ROOT = %r" % media_root,
                'VERDICT_DIR = "/verdicts"': "VERDICT_DIR = %r" % verdicts,
            }))
        base_scan = os.path.join(scripts, "scan-base.py")
        with open(base_scan, "w", encoding="utf-8") as handle:
            handle.write(substitute(base_data["scan.py"], {"CLAMD_PORT = 3310": clamd_port}))

        def scan(case, *, clamd_reply=b"stream: OK\0", answer="SAFE", status=200, raw=None,
                 cut_off=False, payload=PNG, script=ai_scan):
            clamd.reply, provider.answer, provider.status, provider.raw = clamd_reply, answer, status, raw
            provider.cut_off = cut_off
            path = write_file(os.path.join(media_root, "matrix.test", case), payload)
            return run_script(script, path)

        def verdict_of(case):
            with open(os.path.join(verdicts, "matrix.test", case), encoding="ascii") as handle:
                return handle.read().strip()

        cases = [
            # case, kwargs, exit code, verdict word
            ("safe", {"answer": "SAFE"}, 0, "clean"),
            ("unsafe", {"answer": "UNSAFE"}, 1, "unsafe"),
            ("unsure", {"answer": "UNSURE"}, 3, "uncertain"),
            ("unsure_padded", {"answer": " unsure\n"}, 3, "uncertain"),
            ("chatty", {"answer": "I cannot tell if this is SAFE"}, 2, "unavailable"),
            ("provider_500", {"status": 500}, 2, "unavailable"),
            ("provider_garbage", {"raw": b"not json"}, 2, "unavailable"),
            ("provider_schema", {"raw": b"{}"}, 2, "unavailable"),
            # Python exits with 1 on an error nobody caught, and 1 means UNSAFE.
            ("provider_cut_off", {"cut_off": True}, 2, "unavailable"),
            ("virus", {"clamd_reply": b"stream: Eicar-Test-Signature FOUND\0"}, 1, "virus"),
            ("clamd_garbled", {"clamd_reply": b"what\0"}, 2, "unavailable"),
        ]
        for case, kwargs, code, word in cases:
            result = scan(case, **kwargs)
            assert result.returncode == code, "%s: exit %s, expected %s\n%s" % (case, result.returncode, code, result.stderr)
            assert verdict_of(case) == word, "%s: verdict %r, expected %r" % (case, verdict_of(case), word)
            if case == "chatty":
                # A chatty answer describes the picture; it must not reach the logs.
                logged = (result.stdout + result.stderr).upper()
                assert "CANNOT TELL" not in logged, "the model's answer text was logged: %s" % logged
                assert "UNPARSEABLE ANSWER" in logged, "the block must still name its reason"
        assert b"UNSURE" in provider.requests[0], "the prompt must offer the UNSURE answer"

        # Mistral documents no such header; zero retention is approved per
        # account. A request must not claim what nobody grants.
        assert not any("retention" in name.lower() for headers in provider.headers for name in headers)

        # What the model can not judge, or only in part, is never clean, and
        # nothing of it leaves the cluster.
        before = len(provider.requests)
        for case, payload in NOT_JUDGED.items():
            result = scan(case, payload=payload)
            assert result.returncode == 3, "%s: exit %s, expected 3\n%s" % (case, result.returncode, result.stderr)
            assert verdict_of(case) == "uncertain", (case, verdict_of(case))
        assert len(provider.requests) == before, "an unsupported file must not be sent to the provider"

        # Every pixel layout a PNG may have still reaches the model.
        for case, header, unpacked in (
            ("rgba", (3, 2, 8, 6, 0, 0, 0), 2 * (1 + 3 * 4)),
            ("rgb16", (3, 2, 16, 2, 0, 0, 0), 2 * (1 + 3 * 6)),
            ("palette1", (9, 2, 1, 3, 0, 0, 0), 2 * (1 + 2)),
            # Adam7, 3x3: passes 1, 4, 5, 6 and 7 hold 1, 1, 2, 2x1 and 3 pixels.
            ("interlaced", (3, 3, 8, 0, 0, 0, 1), (1 + 1) + (1 + 1) + (1 + 2) + 2 * (1 + 1) + (1 + 3)),
            ("large", (2000, 1500, 8, 2, 0, 0, 0), 1500 * (1 + 6000)),
        ):
            result = scan("png_" + case, payload=png(header=header, packed=zlib.compress(b"\0" * unpacked)))
            assert result.returncode == 0, "%s: %s" % (case, result.stderr)

        # The provider gets the pixels, not where, when or by whom they were taken.
        for case, (original, stripped) in PRIVATE_PICTURES.items():
            assert PRIVATE in original
            result = scan("private_" + case, payload=original)
            assert result.returncode == 0, "%s: %s" % (case, result.stderr)
            content = json.loads(provider.requests[-1])["messages"][0]["content"]
            prefix, encoded = content[1]["image_url"].split(",", 1)
            assert prefix == "data:image/%s;base64" % case
            assert base64.b64decode(encoded) == stripped, "%s: %r" % (case, base64.b64decode(encoded))

        # UNSAFE and a virus stick: once the scanner's cache has expired the
        # script runs again, and no later answer, outage or thumbnail (another
        # file under the same media id) may open the own-risk download.
        thumbnail = png(header=(1, 1, 8, 2, 0, 0, 0), packed=zlib.compress(b"\0" * 4))
        found = b"stream: Eicar-Test-Signature FOUND\0"
        for final, first in (("unsafe", {"answer": "UNSAFE"}), ("virus", {"clamd_reply": found})):
            for case, kwargs in (
                ("SAFE", {"answer": "SAFE"}),
                ("UNSURE", {"answer": "UNSURE"}),
                ("outage", {"status": 500}),
                ("clamd", {"clamd_reply": b"what\0"}),
                ("empty", {"payload": b""}),
            ):
                for size, one, other in (("same size", PNG, PNG), ("full size first", PNG, thumbnail),
                                         ("thumbnail first", thumbnail, PNG)):
                    media, label = "sticky_" + final, "%s after %s, %s" % (case, final, size)
                    assert scan(media, **{"payload": one, **first}).returncode == 1, label
                    assert verdict_of(media) == final, label
                    before = len(provider.requests)
                    result = scan(media, **{"payload": other, **kwargs})
                    assert result.returncode == 1, "%s: exit %s" % (label, result.returncode)
                    assert verdict_of(media) == final, "%s: %s" % (label, verdict_of(media))
                    assert len(provider.requests) == before, "%s: must not be sent to the provider" % label
        # Every other verdict may still change.
        assert scan("changing", answer="UNSURE").returncode == 3
        assert scan("changing", answer="SAFE").returncode == 0 and verdict_of("changing") == "clean"

        # A virus never reaches the provider.
        before = len(provider.requests)
        scan("virus_again", clamd_reply=b"stream: Eicar-Test-Signature FOUND\0")
        assert len(provider.requests) == before, "ClamAV hits must not be sent to the provider"

        # Provider unreachable: render-independent, point the AI check at a closed port.
        unreachable = os.path.join(scripts, "ai-check-unreachable.py")
        with open(unreachable, "w", encoding="utf-8") as handle:
            with open(ai_check, encoding="utf-8") as source:
                handle.write(source.read().replace(
                    "127.0.0.1:%d" % provider.server_address[1], "127.0.0.1:%d" % free_port()))
        path = write_file(os.path.join(media_root, "matrix.test", "unreachable"), PNG)
        result = run_script(unreachable, path)
        assert result.returncode == 2, "an unreachable provider is a failed check: %s" % result.stderr

        # clamd down: a failed check, recorded as unavailable.
        clamd.shutdown()
        clamd.server_close()
        result = scan("clamd_down")
        assert result.returncode == 2 and verdict_of("clamd_down") == "unavailable", result.stderr

        # Unexpected path layouts: the scan still decides, but nothing is written.
        clamd_up = FakeClamd()
        serve(clamd_up)
        with open(ai_scan, encoding="utf-8") as handle:
            relocated = handle.read().replace(clamd_port, "CLAMD_PORT = %d" % clamd_up.server_address[1])
        with open(ai_scan, "w", encoding="utf-8") as handle:
            handle.write(relocated)
        listing = sorted(os.listdir(verdicts))
        deep = write_file(os.path.join(media_root, "matrix.test", "nested", "file"), PNG)
        result = run_script(ai_scan, deep)
        assert result.returncode == 0, result.stderr
        assert sorted(os.listdir(verdicts)) == listing
        assert not os.path.exists(os.path.join(verdicts, "matrix.test", "nested"))
        clamd_up.shutdown()
        clamd_up.server_close()

        spec = importlib.util.spec_from_file_location("scan_ai", ai_scan)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        # Two scans of one picture at once: whichever ends last, the block stays.
        for final in ("unsafe", "virus"):
            module.MEDIA_PATH = os.path.join(media_root, "matrix.test", "both_" + final)
            assert module.record_verdict("uncertain") == "uncertain"
            assert module.record_verdict(final) == final
            for later in ("clean", "uncertain", "unavailable"):
                assert module.record_verdict(later) == final, (final, later)
            assert verdict_of("both_" + final) == final
        assert module.media_key(media_root + "/matrix.test:8448/AbC_d-1") == ("matrix.test:8448", "AbC_d-1")
        for bad in ("/elsewhere/matrix.test/abc", media_root + "/../abc", media_root + "/./abc",
                    media_root + "/matrix.test/a.b", media_root + "/matrix.test/a/b",
                    media_root + "/matrix test/abc", media_root + "/matrix.test/", media_root + "//abc",
                    media_root + "/matrix.test/abc%2F"):
            assert module.media_key(bad) is None, "media_key accepted %r" % bad

        # The base path: ClamAV decides alone and nothing is recorded.
        clamd_base = FakeClamd()
        serve(clamd_base)
        with open(base_scan, encoding="utf-8") as handle:
            moved = handle.read().replace(clamd_port, "CLAMD_PORT = %d" % clamd_base.server_address[1])
        with open(base_scan, "w", encoding="utf-8") as handle:
            handle.write(moved)
        before = len(provider.requests)
        path = write_file(os.path.join(media_root, "matrix.test", "base"), PNG)
        assert run_script(base_scan, path).returncode == 0
        clamd_base.reply = b"stream: Eicar-Test-Signature FOUND\0"
        assert run_script(base_scan, path).returncode == 1
        assert len(provider.requests) == before, "the base path must never call the provider"
        assert not os.path.exists(os.path.join(verdicts, "matrix.test", "base"))
        clamd_base.shutdown()
        clamd_base.server_close()

        assert_verdict_server(ai_data["verdict-server.py"], os.path.join(scratch, "verdict-runtime"))
    finally:
        provider.shutdown()
        provider.server_close()


def request(port: int, method: str, path: str) -> tuple[int, dict, bytes]:
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        connection.request(method, path)
        response = connection.getresponse()
        return response.status, dict(response.getheaders()), response.read()
    finally:
        connection.close()


def assert_verdict_server(source: str, root: str) -> None:
    script = write_file(os.path.join(root, "verdict-server.py"), source.encode("utf-8"))
    directory = os.path.join(root, "verdicts")
    os.makedirs(directory)
    write_file(os.path.join(root, "secret.txt"), b"clean\n")  # outside the store
    for media_id, word in (("clean1", "clean"), ("virus1", "virus"), ("unsafe1", "unsafe"),
                           ("unsure1", "uncertain"), ("failed1", "unavailable"), ("odd1", "maybe")):
        write_file(os.path.join(directory, "matrix.test", media_id), word.encode() + b"\n")
    expired = write_file(os.path.join(directory, "matrix.test", "expired1"), b"clean\n")
    old = time.time() - 7200
    os.utime(expired, (old, old))
    # UNSAFE and a virus outlive the TTL; only a whole entry counts, not a left-over file.
    sticky = [write_file(os.path.join(directory, "matrix.test", word + "-old"), word.encode() + b"\n")
              for word in ("unsafe", "virus")]
    leftover = write_file(os.path.join(directory, "matrix.test", ".unsafe-old.7"), b"unsafe\n")
    for path in (*sticky, leftover):
        os.utime(path, (old, old))
    os.symlink(os.path.join(root, "secret.txt"), os.path.join(directory, "matrix.test", "link1"))

    port = free_port()
    process = subprocess.Popen(
        [sys.executable, script, "--directory", directory, "--port", str(port), "--ttl", "1h",
         "--prune-interval", "0.2"],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )
    try:
        for _ in range(100):
            try:
                if request(port, "GET", "/healthz")[0] == 200:
                    break
            except OSError:
                time.sleep(0.1)
        else:
            raise AssertionError("verdict-server did not start: %s" % process.stderr.read1())

        for media_id, word in (("clean1", "clean"), ("virus1", "virus"), ("unsafe1", "unsafe"),
                               ("unsafe-old", "unsafe"), ("virus-old", "virus"),
                               ("unsure1", "uncertain"), ("failed1", "unavailable")):
            status, headers, body = request(port, "GET", "/verdict/matrix.test/%s" % media_id)
            assert status == 200, (media_id, status)
            assert json.loads(body) == {"verdict": word}
            assert headers["Content-Type"] == "application/json"
            assert headers["Cache-Control"] == "no-store"

        for path in ("/verdict/matrix.test/missing", "/verdict/matrix.test/expired1",
                     "/verdict/matrix.test/odd1", "/verdict/matrix.test/link1", "/verdict/other.test/clean1",
                     "/", "/verdicts"):
            assert request(port, "GET", path)[0] == 404, path

        for path in ("/verdict/../secret.txt", "/verdict/..%2Fsecret.txt", "/verdict/../../etc/passwd",
                     "/verdict/matrix.test/../../secret.txt", "/verdict/..", "/verdict/../secret",
                     "/verdict/./clean1", "/verdict/matrix.test/clean1.", "/verdict/matrix.test/%2e%2e",
                     "/verdict/matrix.test", "/verdict/matrix.test/", "/verdict//clean1",
                     "/verdict/matrix.test/clean1/extra", "/verdict/matrix%20test/clean1"):
            status, headers, body = request(port, "GET", path)
            assert status == 400, (path, status)
            assert b"clean" not in body and headers["Cache-Control"] == "no-store"

        assert request(port, "GET", "/verdict/matrix.test/clean1?x=1")[0] == 200
        for method in ("POST", "PUT", "DELETE", "PATCH", "HEAD", "OPTIONS"):
            status, headers, _ = request(port, method, "/verdict/matrix.test/clean1")
            assert status == 405 and headers.get("Allow") == "GET", (method, status)
        assert os.path.exists(os.path.join(directory, "matrix.test", "clean1")), "a request must never delete"

        # Pruning: entries older than the TTL disappear; fresh ones stay.
        for _ in range(50):
            if not os.path.exists(expired) and not os.path.exists(leftover):
                break
            time.sleep(0.1)
        assert not os.path.exists(expired), "expired verdicts must be pruned"
        assert not os.path.exists(leftover), "half-written files must be pruned"
        assert all(map(os.path.exists, sticky)), "an UNSAFE or virus verdict must not be pruned"
        assert os.path.exists(os.path.join(directory, "matrix.test", "clean1"))
        assert os.path.exists(os.path.join(root, "secret.txt")), "pruning must stay inside the store"
    finally:
        process.terminate()
        process.wait(timeout=10)
        process.stdout.close()
        process.stderr.close()

    spec = importlib.util.spec_from_file_location("verdict_server", script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    # Pruning decides under the lock scan.py writes with. An "unsafe" recorded
    # after the pruner saw the old entry, but before it deletes, must stay.
    store = module.Store(directory, 3600)
    raced = write_file(os.path.join(directory, "matrix.test", "raced1"), b"clean\n")
    os.utime(raced, (old, old))
    with open(os.path.join(directory, ".lock"), "w", encoding="ascii") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        pruner = threading.Thread(target=store.prune)
        pruner.start()
        pruner.join(0.5)
        assert pruner.is_alive() and os.path.exists(raced), "pruning must wait for the writer's lock"
        write_file(raced, b"unsafe\n")
    pruner.join(10)
    assert not pruner.is_alive() and store.read("matrix.test", "raced1") == "unsafe"

    assert module.parse_duration("1h") == 3600
    assert module.parse_duration("30m") == 1800
    assert module.parse_duration("2d") == 172800
    assert module.parse_duration("250ms") == 0.25
    assert module.parse_duration("1500") == 1500
    for bad in ("", "1 hour", "-1h", "h"):
        try:
            module.parse_duration(bad)
        except ValueError:
            continue
        raise AssertionError("parse_duration accepted %r" % bad)


def assert_staged_rollout(chart: str, scratch: str) -> None:
    values = write_values(
        scratch,
        "staged.yaml",
        "mediaScanner:\n"
        "  enabled: true\n"
        "  blockDirectMediaAccess: false\n"
        "  requestSecret:\n"
        "    existingSecret: media-scanner-request-secret\n",
    )
    documents = render(chart, values)
    assert find(documents, "Ingress", "media-scanner-ingress") is not None
    assert find(documents, "Ingress", "media-scanner-direct-media-block-ingress") is None


def main() -> None:
    temporary_directory = tempfile.mkdtemp(prefix="media-scanner-render-")
    try:
        chart = os.path.join(temporary_directory, "chart")
        build_minimal_chart(chart)

        assert_off_by_default(chart)
        assert_clamav_only(chart)
        assert_missing_request_secret_refuses(chart, temporary_directory)
        assert_ai_gate(chart, temporary_directory)
        assert_ai_settings(chart, temporary_directory)
        assert_ai_path(chart)
        assert_scripts_behave(chart, temporary_directory)
        assert_staged_rollout(chart, temporary_directory)
    finally:
        shutil.rmtree(temporary_directory, ignore_errors=True)

    print("media scanner render guard: OK")


if __name__ == "__main__":
    try:
        main()
    except AssertionError as error:
        print("media scanner render guard: FAIL\n%s" % error, file=sys.stderr)
        sys.exit(1)
