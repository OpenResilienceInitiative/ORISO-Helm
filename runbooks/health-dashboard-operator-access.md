# Keycloak access to HealthDashboard image inventory

The public dashboard continues to show service status. The Helm image inventory
requires a Keycloak account with the `view-helm-images` client role on
`health-dashboard`. Use the dashboard image that implements this authorization
before enabling the Helm values. The release and acceptance are tracked in
[HealthDashboard #58](https://github.com/OpenResilienceInitiative/ORISO-HealthDashboard/issues/58).

## Configure the realm

For a new realm, the chart renders the public `health-dashboard` client and its
role in the realm ConfigMap. For an existing realm, Keycloak skips realm
import on startup. Configure the client and the role in the existing realm
through the approved Keycloak admin process before enabling the dashboard.
Use the dashboard client entry, role and role scope mapping from the rendered
ConfigMap as the reference. Importing a whole realm can affect other clients.

The client uses the standard authorization code flow with S256 PKCE and the
installation's own HTTPS origin. Use the exact callback at
`/health/auth/callback` and logout redirect at `/health/`. The access token
must carry the `health-dashboard` audience. The only dashboard role in scope
is `view-helm-images`. Assign it individually to approved operators.

## Required subject claim and existing-client repair

The dashboard requires a signed access token with `exp`, `sub`, `azp` and
`typ`, the dashboard audience, and its dedicated inventory role. Keycloak
supplies the subject (`sub`) through the `basic` default client scope. Keep
`basic` assigned to `health-dashboard`; an empty default-scope list can let
Keycloak sign-in succeed while dashboard validation returns unauthenticated.
Do not relax token validation or enable full scope access to work around this.

The rendered client includes `basic` for new clients. Updating the chart does
not repair a client in an already imported realm. For an existing client,
run the following on the Kubernetes operator host (Python 3 is needed on the
host; the Keycloak image does not need Python, `awk` or `jq`). It adds only the
existing `basic` scope, leaves other scope assignments and roles intact, and
can be repeated. Stop if the client or scope is absent; do not recreate the
realm. The bootstrap-admin credentials stay inside the Keycloak pod.

```bash
python3 - <<'PYTHON'
import json
import subprocess


def kcadm(*args):
    script = r"""
session=$(mktemp -d)
trap 'rm -rf "$session"' EXIT
/opt/keycloak/bin/kcadm.sh config credentials \
  --config "$session/kcadm.config" \
  --server http://localhost:8080/auth --realm master \
  --user "$KEYCLOAK_ADMIN" --password "$KEYCLOAK_ADMIN_PASSWORD" >&2
/opt/keycloak/bin/kcadm.sh "$@" --config "$session/kcadm.config"
"""
    return subprocess.check_output([
        "kubectl", "-n", "caritas", "exec", "deployment/keycloak",
        "-c", "keycloak", "--", "sh", "-ec", script, "sh", *args
    ], text=True)


def unique_id(records, field, value):
    matches = [record for record in records if record.get(field) == value]
    if len(matches) != 1:
        raise SystemExit(f"Expected exactly one {field}={value}; nothing changed.")
    return matches[0]["id"]


client = unique_id(json.loads(kcadm(
    "get", "clients", "-r", "online-beratung",
    "-q", "clientId=health-dashboard", "--fields", "id,clientId"
)), "clientId", "health-dashboard")
scope = unique_id(json.loads(kcadm(
    "get", "client-scopes", "-r", "online-beratung", "--fields", "id,name"
)), "name", "basic")
kcadm("update", f"clients/{client}/default-client-scopes/{scope}",
      "-r", "online-beratung", "-n")
assigned = json.loads(kcadm(
    "get", f"clients/{client}/default-client-scopes",
    "-r", "online-beratung", "--fields", "name"
))
if not any(entry.get("name") == "basic" for entry in assigned):
    raise SystemExit("Scope assignment not confirmed.")
print("PASS: basic scope assigned to health-dashboard.")
PYTHON
```

No image replacement, chart upgrade or pod restart is needed for this existing
client repair. Sign out and sign in again to obtain a fresh token, then verify
operator access, denial without the role, and continued public status. A plain
`curl` without a bearer token still reports `authenticated: false` by design.

## Enable and verify

Use these values with the approved dashboard image and the normal Helm delivery
process.

```yaml
global:
  healthDashboardOperatorAccess: true
healthDashboard:
  ingress:
    enabled: true
    basicAuth: false
```

The chart derives the Keycloak issuer from the installation origin and realm.
Use a signed-out browser to verify public status. Sign in with a permitted
operator and verify that Helm Images loads. Sign in with an account without the
role and verify that services are still visible and the inventory is
unavailable. After logout, verify that the inventory is cleared. Record the
installed chart and image revisions with these results.

## Live Dev release (HealthDashboard#58)

The live Dev release is upgraded with `values.yaml`, `secrets.yaml` and the
live image pins, not with `values-dev.yaml`. Revision 23 (1 Dec 2026) was
rendered that way, so the dashboard pod had no `ORISO_DASHBOARD_OIDC_*`
settings and `/health/api/operator-session` returned `"login": null`. The
existing `online-beratung` realm also had no `health-dashboard` client
("Client not found" on the authorization endpoint).

1. Create the client and role in the existing realm. Render the client entry
   from the chart, then load it with `kcadm.sh` inside the Keycloak pod:

   ```bash
   dashboard_kcadm() {
     kubectl -n caritas exec -i deploy/keycloak -- sh -ec '
       session=$(mktemp -d)
       trap "rm -rf -- \"\$session\"" EXIT
       kcadm() { /opt/keycloak/bin/kcadm.sh "$@" --config "$session/kcadm.config"; }
       kcadm config credentials --server http://localhost:8080/auth --realm master \
         --user "$KEYCLOAK_ADMIN" --password "$KEYCLOAK_ADMIN_PASSWORD"

       case "$1" in
         configure)
           kcadm create clients -r online-beratung -f -
           id=$(kcadm get clients -r online-beratung -q clientId=health-dashboard --fields id --format csv --noquotes)
           test -n "$id"
           kcadm create "clients/$id/roles" -r online-beratung -s name=view-helm-images \
             -s "description=Read HealthDashboard image inventory"
           role=$(kcadm get "clients/$id/roles/view-helm-images" -r online-beratung)
           printf "[%s]\n" "$role" | kcadm create "clients/$id/scope-mappings/clients/$id" -r online-beratung -f -
           ;;
         grant)
           kcadm add-roles -r online-beratung --uusername "${2:?approved operator username is required}" \
             --cclientid health-dashboard --rolename view-helm-images
           ;;
         *)
           exit 2
           ;;
       esac
     ' sh "$@"
   }

   helm template caritas . -n caritas -f values.yaml -f secrets.yaml \
     -f values-dev-operator-access.yaml \
     --show-only charts/online-counseling-keycloak/templates/keycloak-configmap-data.yaml \
     | python3 -c 'import sys,yaml,json; r=json.loads(yaml.safe_load(sys.stdin)["data"]["realm.json"]); print(json.dumps(next(c for c in r["clients"] if c["clientId"]=="health-dashboard")))' \
     > /root/health-dashboard-client.json &&
     dashboard_kcadm configure < /root/health-dashboard-client.json
   ```

   After configuration succeeds, assign `view-helm-images` to each approved
   operator. Run this in the shell where you defined `dashboard_kcadm` and replace
   `approved-operator-username` with that person's Keycloak username. Each
   invocation authenticates separately and cleans up its session.

   ```bash
   dashboard_kcadm grant 'approved-operator-username'
   ```

2. Upgrade with the operator overlay as the last file, after the live pins
   (see `/root/DEV-HELM-UPGRADE-NOTE.txt` on the Dev host for the pins):

   ```bash
   helm upgrade caritas . -n caritas -f values.yaml -f secrets.yaml \
     -f /root/live-pins-current.yaml -f values-dev-operator-access.yaml \
     --wait --timeout 20m
   ```

   Only the dashboard Deployment changes: the pod restarts with
   `ORISO_DASHBOARD_OIDC_ISSUER=https://dev.oriso.org/auth/realms/online-beratung`
   and `ORISO_DASHBOARD_OIDC_CLIENT_ID=health-dashboard`. Keycloak does not
   restart. `tests/render_health_dashboard_dev_live_test.py` pins this.

3. Verify: `curl -s https://dev.oriso.org/health/api/operator-session` returns
   a non-null `login`; then run the checks under "Enable and verify".

Rollback: repeat the upgrade without `values-dev-operator-access.yaml` (or
`helm rollback caritas <previous revision> -n caritas`); the dashboard returns
to public status only. If rollback also requires removing the client, remove
`health-dashboard` in the `online-beratung` realm through the approved
Keycloak admin process.

## Upgrading Dev without operator access

`values-dev.yaml` turns operator access on. The chart then refuses to render
without a public ingress, `basicAuth: false` and `global.enableTls`, so the
inventory can never be served unprotected. Switch operator access off in each
of these cases.

Before any of the commands below, check the live release: Dev runs without
dummy data, but `values-dev.yaml` sets `global.initializeDummyData: true`.
Read the live value with `helm get values caritas -n caritas -a | grep
initializeDummyData` and keep it, so every command passes
`--set global.initializeDummyData=false` after `values-dev.yaml`.

Ingress off:

```bash
helm upgrade --install caritas ./ -n caritas -f values.yaml -f values-dev.yaml \
  -f secrets.yaml \
  --set global.initializeDummyData=false \
  --set healthDashboard.ingress.enabled=false \
  --set global.healthDashboardOperatorAccess=false
```

TLS off, ingress kept:

```bash
helm upgrade --install caritas ./ -n caritas -f values.yaml -f values-dev.yaml \
  -f secrets.yaml \
  --set global.initializeDummyData=false \
  --set global.enableTls=false \
  --set global.healthDashboardOperatorAccess=false
```

Private mode (`healthDashboard.env.ORISO_PUBLIC_MODE=false`) with the ingress
kept: the Dev overlay's `basicAuth: false` makes `/health` public, so the
ingress guard fails even with operator access off. Either drop the
`ORISO_PUBLIC_MODE=false` override, or set `healthDashboard.ingress.basicAuth=true`
together with a valid `healthDashboard.ingress.authSecret` (and operator access
off).

Without operator access the dashboard shows public status only, and the Helm
image inventory stays unavailable.
