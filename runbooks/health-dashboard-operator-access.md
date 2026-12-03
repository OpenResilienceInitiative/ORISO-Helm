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
   helm template caritas . -n caritas -f values.yaml -f secrets.yaml \
     -f values-dev-operator-access.yaml \
     --show-only charts/online-counseling-keycloak/templates/keycloak-configmap-data.yaml \
     | python3 -c 'import sys,yaml,json; r=json.loads(yaml.safe_load(sys.stdin)["data"]["realm.json"]); print(json.dumps(next(c for c in r["clients"] if c["clientId"]=="health-dashboard")))' \
     > /root/health-dashboard-client.json
   kubectl -n caritas exec -i deploy/keycloak -- sh -c '
     k=/opt/keycloak/bin/kcadm.sh; c="--config /tmp/kcadm-hd.config"
     $k config credentials $c --server http://localhost:8080/auth --realm master \
       --user "$KEYCLOAK_ADMIN" --password "$KEYCLOAK_ADMIN_PASSWORD"
     $k create clients $c -r online-beratung -f -
     id=$($k get clients $c -r online-beratung -q clientId=health-dashboard --fields id --format csv --noquotes)
     $k create clients/$id/roles $c -r online-beratung -s name=view-helm-images \
       -s "description=Read HealthDashboard image inventory"
     role=$($k get clients/$id/roles/view-helm-images $c -r online-beratung)
     echo "[$role]" | $k create clients/$id/scope-mappings/clients/$id $c -r online-beratung -f -
     rm -f /tmp/kcadm-hd.config' < /root/health-dashboard-client.json
   ```

   Assign `view-helm-images` only to approved operators:
   `kcadm.sh add-roles -r online-beratung --uusername <operator> --cclientid health-dashboard --rolename view-helm-images`.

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
to public status only. Remove the client with
`kcadm.sh delete clients/<id> -r online-beratung` if it must go too.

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
