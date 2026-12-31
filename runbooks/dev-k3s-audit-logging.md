# Kubernetes audit log on the Dev cluster

The k3s API server on the Dev control plane node can record who changed an object, read a Secret or
opened a shell in a pod (#799). This is node configuration, not part of the Helm release.

| File in this folder | Place on the node |
|---|---|
| `dev-k3s-audit-policy.yaml` | `/var/lib/rancher/k3s/server/audit-policy.yaml` |
| `dev-k3s-audit-config.yaml` | `/etc/rancher/k3s/config.yaml.d/audit.yaml` |

The log is `/var/lib/rancher/k3s/server/logs/audit.log`, one JSON object per line, readable by root only.

## What is recorded

- Every read and change of Secrets and ConfigMaps, and every token request.
- `exec`, `attach`, `port-forward` and proxy requests.
- Every other create, update, patch and delete.

Other reads, node heartbeats, events and permission checks are left out. Only metadata is recorded: time,
user, source address, object name, URL and the error message of a failed request.

**Treat the log like a Secret.** Successful requests do not record the contents of Secrets and ConfigMaps,
but these cases put sensitive data in the log:

- When the API server rejects a change to a Secret as invalid, its error message can contain the Secret,
  including the current value. An unquoted number in `stringData` is enough. The policy cannot filter this.
  Change the affected value after such an error.
- The URL of an `exec` contains the command, with any names or email addresses in it. **Never put a password
  in the arguments of `kubectl exec`.** Send it on standard input instead.

So keep the log on the node, readable by root only. Do not send it to SigNoz or another system unless
`responseStatus.message` and `requestURI` are removed first.

The user is the name in the credentials. People who share one kubeconfig appear under the same name. Use the
source address and the SSH login times to tell them apart.

## Size

About 40,000 records and 40 MB a day, estimated from the API request counters of 12 to 31 December 2026.
Files are kept for 30 days. A new file starts at 100 MB, and at most 20 old files stay, compressed.

## Enable

Restarting k3s makes the Kubernetes API unavailable for a short time. Running pods keep running, but the
cluster cannot replace a failed pod meanwhile. Announce it, and avoid the nightly image rollout, the
backups and the full hour (etcd snapshot).

Run as root on the control plane node, with the two files copied to the current folder.

First check, and take a snapshot:

```sh
export KUBECONFIG=/etc/rancher/k3s/k3s.yaml
kubectl get --raw /readyz; echo
kubectl get nodes
df -h /
grep -rn kube-apiserver-arg /etc/rancher/k3s /etc/systemd/system/k3s.service
k3s etcd-snapshot save --name before-audit
```

**Stop here** unless the API answers `ok`, all nodes are `Ready`, at least 5 GB is free, `grep` prints nothing
and the snapshot was saved. If `kube-apiserver-arg` is already set in `config.yaml`, the new file would replace
that list.

Then install the files and restart:

```sh
install -d -m 700 /var/lib/rancher/k3s/server/logs /etc/rancher/k3s/config.yaml.d
install -m 600 dev-k3s-audit-policy.yaml /var/lib/rancher/k3s/server/audit-policy.yaml
install -m 600 dev-k3s-audit-config.yaml /etc/rancher/k3s/config.yaml.d/audit.yaml

timeout 120 systemctl restart k3s && kubectl get --raw /readyz && echo " RESTART OK" || echo "FAILED: roll back"
```

The command waits until k3s has started. Unless it prints `RESTART OK`, roll back. An invalid policy file stops
the API server from starting. The reason is in `journalctl -u k3s -n 50`.

## Check

```sh
kubectl get nodes
kubectl get pods -A | grep -vE 'Running|Completed'
kubectl -n caritas create secret generic audit-probe --from-literal=value=audit-probe-content
kubectl -n caritas get secret audit-probe -o name
kubectl -n caritas exec deploy/frontend -- true
kubectl -n caritas delete secret audit-probe

L=/var/lib/rancher/k3s/server/logs/audit.log
grep audit-probe $L | tail -5                        # create, get and delete, with user and time
grep '"subresource":"exec"' $L | tail -1
grep -cE 'audit-probe-content|YXVkaXQtcHJvYmUtY29udGVudA' $L   # must be 0
stat -c '%a %U %n' $L                                # 600 root
```

After 24 hours, note the size in #799: `du -sh /var/lib/rancher/k3s/server/logs`.

## Roll back

```sh
rm /etc/rancher/k3s/config.yaml.d/audit.yaml
timeout 120 systemctl restart k3s && kubectl get --raw /readyz && echo " RESTART OK"
```

The log files stay until someone deletes them, because only the API server removes old ones.
