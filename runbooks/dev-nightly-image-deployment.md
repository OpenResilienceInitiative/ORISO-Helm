# Nightly Dev image deployment

The Dev master schedules `/usr/local/sbin/oriso-dev-deploy-all` at 01:00 UTC. The [versioned launcher](../scripts/oriso-dev-deploy-all) uses the existing per-service deploy scripts. Review this release step with the Dev operator before applying it.

TenantService search now assumes the UserService batch endpoint is available. The launcher starts TenantService only after the UserService child succeeds. That child waits for Deployment readiness and verifies the installed image digest. If UserService is blocked, fails or times out, the launcher withholds TenantService. The other backend jobs still run in parallel, and the frontend wave starts after the backend wave finishes. [Directory rollout issue](https://github.com/OpenResilienceInitiative/ORISO-TenantService/issues/390)

## First installation from the reviewed Git revision

The example expects the unmanaged launcher read from Dev on 21 November 2026. Compare and review the installed script first if its digest has changed. Check that the UserService child still waits for rollout readiness and verifies the digest.

Run the following from the reviewed checkout on the Dev master during the approved window.

```bash
(
  set -euo pipefail
  installed=/usr/local/sbin/oriso-dev-deploy-all
  exec 9>/var/lock/oriso-dev-image-deploy.lock
  flock -n 9
  printf '%s  %s\n' '8ea0945b70531710b2c3079440bff3d4e40af6e1566ff102485d28ac4ded4600' "$installed" |
    sha256sum --check --status

  previous=$(mktemp -d /root/oriso-dev-deploy-all.XXXXXX)
  cp -p "$installed" "$previous/"
  staged=$(mktemp /usr/local/sbin/.oriso-dev-deploy-all.XXXXXX)
  trap 'rm -f "$staged"' EXIT
  install -m 0755 scripts/oriso-dev-deploy-all "$staged"
  bash -n "$staged"
  mv -T "$staged" "$installed"
  printf 'Previous launcher saved in %s\n' "$previous"
)
```

Run `/usr/local/sbin/oriso-dev-deploy-all --dry-run` after releasing the lock. The output should list UserService before TenantService. Keep the previous launcher until the nightly log confirms UserService succeeded before TenantService started. Verify the synthetic directory lookup after the successful rollout.

## Roll back the launcher

Use the same reviewed checkout. Set `PREVIOUS_LAUNCHER` to the saved file from the first installation. This check refuses to replace an installed launcher that has changed since the review.

```bash
(
  set -euo pipefail
  : "${PREVIOUS_LAUNCHER:?Set the saved launcher path}"
  installed=/usr/local/sbin/oriso-dev-deploy-all
  exec 9>/var/lock/oriso-dev-image-deploy.lock
  flock -n 9
  if ! cmp -s scripts/oriso-dev-deploy-all "$installed"; then
    printf 'The installed launcher differs from the reviewed checkout.\n' >&2
    exit 1
  fi

  staged=$(mktemp /usr/local/sbin/.oriso-dev-deploy-all.XXXXXX)
  trap 'rm -f "$staged"' EXIT
  install -m 0755 "$PREVIOUS_LAUNCHER" "$staged"
  bash -n "$staged"
  mv -T "$staged" "$installed"
)
```

The offline review fixtures use local synthetic subprocesses. Run them with `python3 -m unittest discover -s tests -p 'test_dev_nightly_deploy.py'`.

## Pin each service to its branch HEAD image (Helm #183)

The per-service scripts under `/root/deploy-script` resolve the mutable `:dev` tag (Pre-Dev scripts use `:pre-dev`) and pin the digest it names. When two merges publish seconds apart, that tag can end on the older image. The deploy then reports success while running old code. [Helm #183](https://github.com/OpenResilienceInitiative/ORISO-Helm/issues/183) records one such case.

[`scripts/resolve_branch_image.py`](../scripts/resolve_branch_image.py) closes that gap without trusting the mutable tag. Give it the image repository and the full branch HEAD commit. It reads the immutable `sha-<first 7 characters>` tag that each publish pushes, verifies every manifest against its sha256, and requires the `org.opencontainers.image.revision` label of every platform image to equal that commit. On success it prints `repository@sha256:<index digest>` and nothing else.

| Exit | Meaning | Deploy script action |
|---|---|---|
| 0 | Pinned image printed | Run `kubectl set image` with exactly that output |
| 3 | The HEAD image is not published yet | Skip this service; the next run retries |
| 4 | The image names another commit, or has no runnable platform | Stop and investigate |
| 5 | Registry or network failure | Stop; nothing was deployed |
| 2 | Wrong arguments | Fix the script |

With `--mutable-tag dev`, it also reports on stderr when the mutable tag points elsewhere. That report is informational; the pinned output is still the HEAD image.

Example for AgencyService. Change only the repository, the image name and the Deployment per service:

```bash
head=$(git ls-remote https://github.com/OpenResilienceInitiative/ORISO-AgencyService refs/heads/dev | cut -f1)
[[ $head =~ ^[0-9a-f]{40}$ ]] || { echo "Could not read the dev HEAD" >&2; exit 1; }
image=$(python3 /opt/oriso/helm/scripts/resolve_branch_image.py \
  ghcr.io/openresilienceinitiative/oriso-agencyservice "$head" --mutable-tag dev) || exit $?
kubectl --namespace caritas set image deployment/agencyservice agencyservice="$image"
kubectl --namespace caritas rollout status deployment/agencyservice --timeout=300s
```

Use the reviewed checkout path that holds the other Helm scripts on the host in place of `/opt/oriso/helm`. The resolver needs Python 3 and anonymous HTTPS read access to GHCR; the ORISO images are public. Element Call keeps its stricter provenance check in [element-call-dev-provenance.md](element-call-dev-provenance.md).

Run the offline tests with `python3 -m unittest tests/test_resolve_branch_image.py`.

Changing the installed per-service scripts is an operator step. Record it with the operator before the next nightly run, and compare one service's log with the resolved commit afterwards. Serialising the publish workflows in each service repository (a `concurrency` group per branch) remains a separate hardening item in #183.
