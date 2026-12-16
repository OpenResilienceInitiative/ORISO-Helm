# Staging image fixes for #751

The chart keeps its existing image references until the patched images have
been published and the verified overlay has been applied. Infisical has its
own release. No build step needs a kubeconfig.

## Maintenance

Once the changes reach the default branch, the daily maintenance workflow
rebuilds each target independently from its pinned source. It checks the
rebuilt OS packages, runs the Synapse and ZooKeeper regression tests and
does not publish images or change tickets. Dependabot checks Docker base
references and GitHub Actions weekly. Review application compatibility
before merging updates. Keep the Synapse call compatibility guard and the
ZooKeeper server version constraint in mind.

Compare the deployed digests and their scans separately. A daily rebuild
does not establish which image runs in any environment. Keep the release
field empty until the matching GitHub release is published. A planning
option or release branch is insufficient evidence.

## Build and test

Use a native Linux amd64 builder with Docker BuildKit, Python, PyYAML, dpkg
and Trivy. For other node architectures verify upstream support and repeat
the tests on each platform. The Infisical base is amd64 only.

```bash
set -euo pipefail
export SYNAPSE_TEST_IMAGE=local/synapse:751
reports="$(mktemp -d)"
for name in synapse zookeeper controller infisical; do
  docker build --no-cache --target "$name" -t "local/$name:751" scripts/security-images
  trivy image --image-src docker --scanners vuln --pkg-types os --list-all-pkgs \
    --format json --output "$reports/$name.local.json" "local/$name:751"
  python scripts/security-images/check.py "$name" "$reports/$name.local.json"
done
python tests/synapse_group_policy_bootstrap_recovery.py
python tests/synapse_group_policy_integration.py --database=sqlite
python tests/synapse_group_policy_integration.py --database=postgres
python tests/render_security_images_test.py
bash tests/zookeeper_image_restart.sh local/zookeeper:751
```

Keep reports outside Git. The check rejects a regression in the target
packages and critical OS findings with a listed fix. Critical findings
without a listed fix still require review. Record affected functions,
ownership, next review date and disposition in the internal register.
Review other severities and application dependencies separately.

- ZooKeeper's stock probes use nc or openssl. Check custom hooks for curl.
  The Debian 13 build retains the SigNoz server and its bundled JVM.
  Verify readiness, TLS, any Kerberos configuration, persisted data and
  ClickHouse writes after restart. Review the JVM lifecycle separately.
- Confirm that no Infisical integration shells out to ssh, scp or sftp.
  The runtime also drops Linux development headers and dependent build
  tools. Verify TOTP login, SMB, secret sync and any native extensions
  without an on-start build.
- Verify TLS, WebSockets and routing with the rebuilt controller. Plan the
  migration off the retired controller under #667.
- Test Matrix login, messaging and a two-person call. The opt-in AVV
  group policy accepts only the reviewed Synapse digest. If enabled,
  review the new digest and update the allowlist and tests before deploying.
  Keep the policy enabled.

## Deploy by digest

Publish the tested images through the approved registry process. For each
published image, set `name` to its build target and `ref` to the full
`registry/repository@sha256:…` reference returned by the registry. Confirm
the image ID matches the tested local build on the same platform. Use a
fresh directory for each release.

```bash
docker pull "$ref"
test "$(docker image inspect --format '{{.Id}}' "$ref")" = \
     "$(docker image inspect --format '{{.Id}}' "local/$name:751")"
trivy image --image-src docker --scanners vuln --pkg-types os --list-all-pkgs \
  --format json --output "$reports/$name.json" "$ref"
python scripts/security-images/check.py "$name" "$reports/$name.json"
```

Generate the overlay from the three chart-managed reports.

```bash
python scripts/security-images/values.py "$reports" > "$reports/images.yaml"
```

Load the file last in the staging release values. Confirm the rendered
controller, Synapse, MatrixRTC bootstrap (when enabled), ZooKeeper and its
init container use the intended repositories and digests. Check for a
global registry override. Configure the verified Infisical digest in its
own release. Save the previous revisions, deploy in stages, verify health
after each change and re-scan the running digests. If a health check fails,
stop promotion and restore the affected revision with its previous values.
Treat a rollback as reopening the corresponding findings.
