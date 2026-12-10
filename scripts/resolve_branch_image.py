#!/usr/bin/env python3
"""Print the image built from a branch HEAD as repository@sha256:<index digest>.

Helm #183: deploy scripts resolved the mutable branch tag (`:dev`, `:pre-dev`)
and pinned whatever digest it named. Two publishes seconds apart once left
that tag on the older image, and the deploy reported success with old code.

This resolver ignores the mutable tag for the decision. It reads the immutable
`sha-<first 7 of commit>` tag that every service publish already pushes,
checks the body against its digest, and requires every runnable platform's
`org.opencontainers.image.revision` label to equal the full expected commit.
If the image for that commit is missing or names another commit, it prints
nothing and exits non-zero, so the calling deploy stops before `kubectl`.

Exit codes: 0 pinned, 2 usage, 3 not published yet, 4 wrong or missing
revision, 5 registry or network failure.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from typing import Callable

EXIT_NOT_PUBLISHED = 3
EXIT_WRONG_REVISION = 4
EXIT_REGISTRY = 5

REVISION_LABEL = "org.opencontainers.image.revision"
INDEX_TYPES = {
    "application/vnd.oci.image.index.v1+json",
    "application/vnd.docker.distribution.manifest.list.v2+json",
}
MANIFEST_TYPES = {
    "application/vnd.oci.image.manifest.v1+json",
    "application/vnd.docker.distribution.manifest.v2+json",
}
ACCEPT_MANIFEST = ", ".join(sorted(INDEX_TYPES | MANIFEST_TYPES))
COMMIT = re.compile(r"[0-9a-f]{40}")
DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
# host/path without tag or digest, lowercase as registries require.
REPOSITORY = re.compile(r"(?P<host>[a-z0-9.-]+\.[a-z]{2,}(?::[0-9]+)?)/(?P<path>[a-z0-9._/-]+)")
TIMEOUT_SECONDS = 20
MAX_DOCUMENT_BYTES = 4 * 1024 * 1024


class NotFound(Exception):
    """The registry has no manifest or blob at this reference."""


class RegistryError(Exception):
    """The registry answered in a way that cannot be trusted or used."""


class HttpRegistry:
    """Registry v2 reads with the anonymous bearer-token flow (GHCR, Docker Hub)."""

    def __init__(self, base_url: str, repository: str, *, allow_insecure_for_tests: bool = False):
        if not base_url.startswith("https://") and not allow_insecure_for_tests:
            raise ValueError("registry access must use HTTPS")
        self.base_url = base_url.rstrip("/")
        self.repository = repository
        self.token: str | None = None

    def _open(self, url: str, accept: str) -> urllib.request.addinfourl:
        headers = {"Accept": accept}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        return urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=TIMEOUT_SECONDS)

    def _fetch_token(self, challenge: str) -> None:
        if not challenge.lower().startswith("bearer "):
            raise RegistryError("registry requires an unsupported authentication scheme")
        fields = dict(re.findall(r'(\w+)="([^"]*)"', challenge))
        realm = fields.pop("realm", "")
        if not realm.startswith(("https://", self.base_url + "/")):
            raise RegistryError("registry token endpoint is not HTTPS")
        fields["scope"] = f"repository:{self.repository}:pull"
        with urllib.request.urlopen(f"{realm}?{urllib.parse.urlencode(fields)}", timeout=TIMEOUT_SECONDS) as answer:
            payload = json.loads(answer.read(MAX_DOCUMENT_BYTES))
        self.token = payload.get("token") or payload.get("access_token")
        if not self.token:
            raise RegistryError("registry returned no pull token")

    def get(self, path: str, accept: str) -> tuple[dict[str, str], bytes]:
        url = f"{self.base_url}/v2/{self.repository}/{path}"
        for attempt in (1, 2):
            try:
                with self._open(url, accept) as answer:
                    return dict(answer.headers.items()), answer.read(MAX_DOCUMENT_BYTES + 1)
            except urllib.error.HTTPError as error:
                if error.code == 404:
                    raise NotFound(path) from None
                if error.code == 401 and attempt == 1:
                    self._fetch_token(error.headers.get("WWW-Authenticate", ""))
                    continue
                raise RegistryError(f"registry answered HTTP {error.code} for {path}") from None
        raise RegistryError(f"registry refused {path}")


def registry_for(host: str, repository: str) -> HttpRegistry:
    base = "https://registry-1.docker.io" if host == "docker.io" else f"https://{host}"
    return HttpRegistry(base, repository)


def _document(registry, reference: str, accept: str, *, manifest: bool) -> tuple[str, dict, str]:
    """Fetch a manifest or blob, verify its sha256, and return (digest, json, media type)."""
    headers, body = registry.get(f"{'manifests' if manifest else 'blobs'}/{reference}", accept)
    if len(body) > MAX_DOCUMENT_BYTES:
        raise RegistryError(f"{reference} is larger than expected")
    actual = "sha256:" + hashlib.sha256(body).hexdigest()
    headers = {name.lower(): value for name, value in headers.items()}
    claimed = headers.get("docker-content-digest", actual if not manifest else "")
    if DIGEST.fullmatch(reference) and reference != actual:
        raise RegistryError(f"{reference} does not match its content")
    if claimed != actual:
        raise RegistryError(f"{reference} does not match the digest the registry reported")
    try:
        document = json.loads(body)
    except ValueError:
        raise RegistryError(f"{reference} is not JSON") from None
    if not isinstance(document, dict):
        raise RegistryError(f"{reference} is not a JSON object")
    media_type = document.get("mediaType") or headers.get("content-type", "").split(";")[0].strip()
    return actual, document, media_type


def _revisions(registry, reference: str) -> tuple[str, set[str]]:
    """Return the manifest digest and the revision labels of every runnable platform."""
    digest, document, media_type = _document(registry, reference, ACCEPT_MANIFEST, manifest=True)
    if media_type in INDEX_TYPES:
        children = [entry for entry in document.get("manifests") or []
                    if isinstance(entry, dict) and (entry.get("platform") or {}).get("os") not in (None, "unknown")]
        if not children:
            raise LookupError(f"{reference} lists no image for a real platform")
        manifests = []
        for child in children:
            child_digest = child.get("digest", "")
            if not DIGEST.fullmatch(child_digest):
                raise RegistryError(f"{reference} lists an invalid digest")
            manifests.append(_document(registry, child_digest, ACCEPT_MANIFEST, manifest=True)[1])
    elif media_type in MANIFEST_TYPES:
        manifests = [document]
    else:
        raise RegistryError(f"{reference} has unsupported media type {media_type!r}")

    revisions = set()
    for manifest in manifests:
        config_digest = (manifest.get("config") or {}).get("digest", "")
        if not DIGEST.fullmatch(config_digest):
            raise RegistryError(f"{reference} has an invalid config digest")
        config = _document(registry, config_digest, "*/*", manifest=False)[1]
        labels = (config.get("config") or {}).get("Labels") or {}
        revisions.add(str(labels.get(REVISION_LABEL, "")))
    return digest, revisions


def main(argv: list[str] | None = None,
         registry_factory: Callable[[str, str], object] = registry_for) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("repository", help="image repository without tag, e.g. ghcr.io/org/oriso-agencyservice")
    parser.add_argument("commit", help="full 40-character branch HEAD commit the deploy must run")
    parser.add_argument("--mutable-tag", help="branch tag (dev, pre-dev) to compare and report; never deployed")
    args = parser.parse_args(argv)

    repository = REPOSITORY.fullmatch(args.repository)
    if not repository:
        parser.error("repository must be host/path without a tag or digest")
    if not COMMIT.fullmatch(args.commit) or args.commit == "0" * 40:
        parser.error("commit must be the full 40-character lowercase commit")
    if args.mutable_tag is not None and not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}", args.mutable_tag):
        parser.error("mutable tag is not a valid tag")

    registry = registry_factory(repository["host"], repository["path"])
    immutable_tag = f"sha-{args.commit[:7]}"
    try:
        try:
            digest, revisions = _revisions(registry, immutable_tag)
        except NotFound:
            print(f"No image for {args.commit} yet: {args.repository}:{immutable_tag} is missing. "
                  "Wait for its publish to finish; nothing was deployed.", file=sys.stderr)
            return EXIT_NOT_PUBLISHED
        except LookupError as error:
            print(f"Refusing {args.repository}:{immutable_tag}: {error}.", file=sys.stderr)
            return EXIT_WRONG_REVISION
        if revisions != {args.commit}:
            found = ", ".join(sorted(revision or "<no revision label>" for revision in revisions))
            print(f"Refusing {args.repository}:{immutable_tag}: it was built from {found}, "
                  f"not {args.commit}.", file=sys.stderr)
            return EXIT_WRONG_REVISION

        if args.mutable_tag:
            try:
                mutable_digest, mutable_revisions = _revisions(registry, args.mutable_tag)
            except (NotFound, LookupError):
                mutable_digest, mutable_revisions = "", {"<missing>"}
            if mutable_digest != digest:
                print(f"Note: {args.repository}:{args.mutable_tag} points at "
                      f"{', '.join(sorted(mutable_revisions))}, not the branch HEAD {args.commit}. "
                      f"Pinning the HEAD image instead (Helm #183).", file=sys.stderr)
    except (RegistryError, OSError, ValueError) as error:
        print(f"Could not verify {args.repository}: {error}", file=sys.stderr)
        return EXIT_REGISTRY

    print(f"{args.repository}@{digest}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
