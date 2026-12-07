# Appointment encryption master key

UserService encrypts appointment times with one data key per tenant (ADR-042 §4,
OpenResilienceInitiative/ORISO-UserService#1880). The data keys are stored in the
database, wrapped by a **master key** that lives only in a Kubernetes Secret.

**Losing the master key loses every encrypted appointment.** A database backup
without the master key cannot be read. Treat the key like the age identity of the
database backups: one per environment, stored apart from the database and its
backups.

## Rules

- One master key per environment (Pre-Dev, Dev, Staging, Production). Never copy
  a key from one environment to another.
- Never put the key into Git, a values file, `secrets.yaml`, a ticket, Slack or a
  log. The chart only references the Secret by name.
- Only the UserService pod mounts the Secret. The chart does not restrict who else
  can read Secrets in the namespace: check that only cluster operators have `get`
  on Secrets there (`kubectl auth can-i get secret/userservice-appointment-key
  -n "$NAMESPACE" --as=<user>`), and do not grant it to support or CI accounts.
- Secrets must be encrypted at rest in the cluster's datastore (ADR-042 §4). On
  k3s check `k3s secrets-encrypt status` on a server node: `Encryption Status:
  Enabled`. If it is not, enable it before creating the key.
- Back the key up **separately** from the MariaDB backups (different storage,
  different access). A restore needs both: the database dump and this key.

## Create the key for an environment

Run on an operator machine with `kubectl` access to the environment's namespace.

```bash
NAMESPACE=<namespace>
KEY_ID=$(date -u +%Y%m)          # e.g. 202612; at most 32 characters
umask 077
openssl rand -base64 32 > appointment-master-key
kubectl -n "$NAMESPACE" create secret generic userservice-appointment-key \
  --from-file=master-key=appointment-master-key \
  --from-literal=master-key-id="$KEY_ID"
```

Then store `appointment-master-key` and its id in the environment's key backup
(password manager vault or offline medium agreed with Operations, **not** the
MariaDB backup location), and delete the local file:

```bash
shred -u appointment-master-key 2>/dev/null || rm -P appointment-master-key
```

## Enable it in the chart

In the environment overlay:

```yaml
userService:
  appointmentEncryption:
    enabled: true
    existingSecret:
      name: userservice-appointment-key
```

`helm template` fails when `enabled` is true and no Secret name is given, so a pod
never starts without its key. UserService itself refuses to start with a missing
or malformed key.

## Check

```bash
kubectl -n "$NAMESPACE" get secret userservice-appointment-key -o jsonpath='{.data}' | jq 'keys'
# ["master-key","master-key-id"]   — never print the values
```

After the rollout, the table `appointment_data_key` holds one row per tenant that
wrote an encrypted appointment; `wrapped_key` is binary and `master_key_id` equals
the id above.

## Restore

1. Restore the Secret from the key backup **before** UserService starts
   (same name, same `master-key` and `master-key-id`).
2. Restore the database (see `mariadb-isolated-restore.md`).
3. Start UserService. If it logs "A data key does not open with this master
   key", the Secret belongs to another environment or another key id.

## Rotation

- Data keys rotate yearly on their own (`rotationPeriod`, default `P365D`).
- **On suspicion of a leak** set `userService.appointmentEncryption.rotateBefore`
  to the current UTC instant (e.g. `2026-12-07T10:00:00Z`) and roll out: the next
  daily run (04:00) gives every tenant a new data key. Remove the value once done.
- **Changing the master key** (new key and a new id), e.g. on suspicion that the
  master key itself leaked:
  1. Back up the new key apart from the database, as for the first key.
  2. In the same Secret set `previous-master-key` / `previous-master-key-id` to the
     current values, and `master-key` / `master-key-id` to the new ones. Roll out
     UserService. It refuses to start if a stored data key belongs to neither id.
  3. The next daily run (04:00) re-wraps every data key under the new master key.
     The log line is `Appointment data keys re-wrapped under the current master key: <n>`.
     The data keys themselves do not change, so no appointment is re-encrypted.
  4. Check: `SELECT master_key_id, COUNT(*) FROM appointment_data_key GROUP BY master_key_id`
     shows only the new id.
  5. Remove the two `previous-*` keys from the Secret and roll out again. Old backups
     still need the old master key; keep its backup as long as those database backups.
  If the old master key may have leaked together with a database copy, also set
  `rotateBefore` (above) so the data keys themselves are replaced.
