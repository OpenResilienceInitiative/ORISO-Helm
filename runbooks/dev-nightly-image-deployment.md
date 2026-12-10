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
| 0 | Pinned image printed | Run `kubectl set image` with exactly that output, then read it back |
| 3 | The HEAD image was still not published after `--wait-seconds` | Log it and exit 0, so the launcher records no failure; the next nightly run retries |
| 4 | The image names another commit, or has no runnable platform | Exit non-zero and investigate |
| 5 | Registry, network or content failure, including a tag whose platform images are missing | Exit non-zero; nothing was deployed |
| 2 | Wrong arguments | Fix the script |

`--wait-seconds 900` follows Frank's decision of 10 December: when a merge lands just before the nightly run, the script re-checks every minute for up to 15 minutes before it skips the service. Brief registry or network errors during the wait are retried too; content that fails verification is not. The launcher allows each service script 30 minutes: the wait, the image check, and the 5-minute rollout check, with room for slow registry calls. Services run in parallel inside a wave, but UserService and TenantService run one after the other. If both wait, the backend wave and the launcher lock can last up to about an hour, so plan launcher maintenance outside 01:00–02:15 UTC. The HEAD is read once, when the service script starts. A commit merged during the wait is deployed the next night.

With `--mutable-tag dev`, it also reports on stderr when the mutable tag points elsewhere or cannot be read. That report never changes the result; the printed image is still the verified HEAD image.

Example for AgencyService. Change only the repository, the image name, the Deployment and the container per service:

```bash
#!/usr/bin/env bash
set -euo pipefail
deployment=agencyservice
container=agencyservice
head=$(git ls-remote https://github.com/OpenResilienceInitiative/ORISO-AgencyService refs/heads/dev | cut -f1)
[[ $head =~ ^[0-9a-f]{40}$ ]] || { echo "Could not read the dev HEAD" >&2; exit 1; }

status=0
image=$(python3 /opt/oriso/helm/scripts/resolve_branch_image.py \
  ghcr.io/openresilienceinitiative/oriso-agencyservice "$head" --mutable-tag dev \
  --wait-seconds 900) || status=$?
if (( status == 3 )); then
  echo "SKIP $deployment: image for $head not published after 15 min" >&2
  exit 0
fi
(( status == 0 )) || exit "$status"

kubectl --namespace caritas set image "deployment/$deployment" "$container=$image"
kubectl --namespace caritas rollout status "deployment/$deployment" --timeout=300s
running=$(kubectl --namespace caritas get "deployment/$deployment" \
  -o "jsonpath={.spec.template.spec.containers[?(@.name==\"$container\")].image}")
[[ $running == "$image" ]] || { echo "Deployment runs $running, expected $image" >&2; exit 1; }
```

A skipped service exits 0, so the launcher still reports the other services normally. UserService is the exception: TenantService needs the new UserService endpoint, so `deploy-userservice-dev.sh` should exit non-zero on a skip. The launcher then withholds TenantService, as it does when UserService fails.

Use the reviewed checkout path that holds the other Helm scripts on the host in place of `/opt/oriso/helm`. The resolver needs Python 3 and anonymous HTTPS read access to GHCR; the ORISO images are public. Element Call keeps its stricter provenance check in [element-call-dev-provenance.md](element-call-dev-provenance.md).

Run the offline tests with `python3 -m unittest tests/test_resolve_branch_image.py`.

Changing the installed per-service scripts is an operator step. Record it with the operator before the next nightly run, and compare one service's log with the resolved commit afterwards. Serialising the publish workflows in each service repository (a `concurrency` group per branch) remains a separate hardening item in #183.
