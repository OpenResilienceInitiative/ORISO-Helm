# Media scanner (fail-closed media downloads)

Part of epic ORISO-Admin#366 phase 2, issue #283, decision ADR-019.

A client only receives a media file after matrix-content-scanner has cleared it.
Everything below is **off by default**: an untouched chart deploys no scanner,
adds no route, and points no client anywhere. Turning it on is a deliberate,
per-environment act.

## What it deploys

With `mediaScanner.enabled: true`:

| Object | Purpose |
| --- | --- |
| `Deployment/media-scanner` | matrix-content-scanner plus a ClamAV sidecar; virus scan only |
| `Service/media-scanner` | ClusterIP `:8080` |
| `ConfigMap/media-scanner-config` | scanner config plus the virus-only scan script |
| `Ingress/media-scanner-ingress` | `/_matrix/media_proxy` → scanner |
| `Ingress/media-scanner-direct-media-block-ingress` | 403 on the unscanned route |

and `VITE_MEDIA_SCANNER_URL` in the frontend configmap, so clients know where
the scanner lives. While the scanner is off that value is the empty string.
`VITE_MEDIA_SCANNER_IMAGE_CHECK` is always `"false"`: this base scanner never
runs the AI image check, not even with `aiCheck.enabled`.

With `aiCheck.enabled` as well (and its gates, see below), a second, separate
path is added. See "Two check paths".

| Object | Purpose |
| --- | --- |
| `Deployment/media-scanner-ai` | matrix-content-scanner, ClamAV sidecar, verdict sidecar; ClamAV then the AI check |
| `Service/media-scanner-ai` | ClusterIP `:8080` (scanner), `:8081` (verdicts) |
| `ConfigMap/media-scanner-ai-config` | scanner config, AI scan script, `ai-check.py`, `verdict-server.py` |
| `Ingress/media-scanner-ai-ingress` | `/_media_ai/...` → AI scanner and verdict sidecar, prefix rewritten away |

## Dev intake scanner for UserService

The Dev overlay also sets `userService.uploadScanner.enabled`. This adds a
separate ClamAV process beside each UserService replica. It checks counsellor
pictures and, with the matching UserService build, files sent through the
legacy multipart endpoint before storage. The existing Matrix download gate
remains independent. The sidecar never receives encryption keys from the
browser. It cannot inspect the content of a direct encrypted Matrix upload.

The chart default, Pre-Dev and production keep this sidecar off. For Dev,
check the **actual** values supplied to the release. The cluster may have a
separate values file. Account for the extra scanner on every replica plus the
temporary rolling-update replica. Budget 1 GiB requested and 3 GiB maximum
per scanner, 1 GiB ephemeral space for signatures, 32 MiB for update logs
and 256 MiB of memory-backed temporary storage. The Dev download scanner's
memory ceiling also rises to 3 GiB. Observe memory and signature freshness
across a real update before expanding the rollout.

1. Confirm room for the surge, image access, the restricted execution context
   and outbound signature updates. Use the already pinned ClamAV image for
   both the seed step and the scanner. No new application secret is needed.
2. Roll out the sidecar **before** the matching UserService change. It listens
   only on the replica's loopback interface. The local service port, timeout
   and opt-in are injected into the app. No port is published. The scanner
   starts with a copy of the bundled signatures, then freshclam updates them.
3. Check that the normal app remains ready during warm-up. Only scan-dependent
   requests should report that scanning is unavailable. Confirm the scanner
   is answering and signatures are current before accepting uploads.
4. Test a synthetic picture and an allowed attachment. Verify the approved
   benign scanner fixture and outage cases in an isolated test stack. A
   blocked scan must not create a message or stored file via UserService.
5. For rollback, keep both scan gates available. Disabling the sidecar removes
   the local scanner, its volumes and environment settings. The new server
   then refuses affected uploads until a healthy scanner is restored. Never
   route rejected requests to an unchecked path.

Run `python3 tests/render_userservice_upload_scanner_test.py` for overlay
checks. With the pinned image already available, run
`python3 tests/userservice_upload_scanner_smoke.py` for the offline Docker
check. It disables updates only in the isolated container and checks the
actual loopback listener with a PDF, DOCX and the standard harmless scanner
test file. It cannot confirm live signature updates or Dev capacity.

## The fail-closed contract

The scan script exits non-zero for every outcome that is not a clean file, and
the scanner then simply does not release it — the file stays in the media
repository, undownloadable.

| Exit | Meaning | Cached? |
| --- | --- | --- |
| 0 | clean | yes |
| 1 | the file was rejected (infected, unsafe imagery) | yes |
| 2 | the check could not be performed (clamd down, timeout, garbled reply) | **no** |
| 3 | the AI check answered UNSURE or can not judge the file (AI path only); still blocks | yes |

Separating 1 from 2 matters: a signature-update outage or a restarting clamd
must not pin a perfectly clean file to "blocked" for the whole cache TTL. Both
still block right now — only the memory of the verdict differs.

Two further edges are closed on purpose:

- **No fallback backend.** If the scanner is down or scaled to zero, the edge
  answers 5xx. There is no rule that quietly sends the request to Synapse.
- **No unscanned route.** `blockDirectMediaAccess` (default `true`) answers 403
  on `/_matrix/media/{v3,r0,v1}/{download,thumbnail}` and
  `/_matrix/client/v1/media/{download,thumbnail}`. The ingress-nginx denylist
  covers IPv4 and IPv6 and returns the controller's HTML 403 response. Uploads
  stay open so the scanner can fetch each file for inspection.

One consequence deserves its own sentence: `allowedMimeTypes` is enforced on
the download path, so it retroactively applies to media that was uploaded
before the scanner existed. The default list is the four image formats the
product lets users upload; any PDF, audio, or video file already sitting in
the media repository becomes undownloadable the moment the scanner is
enabled. That is the intended fail-closed behaviour — if an environment holds
legitimate pre-scanner media in other formats, widen the list deliberately
before flipping `enabled`.

## Enabling it (ClamAV only)

1. Create the request secret out-of-band. It derives the key pair the scanner
   uses to decrypt Olm-encrypted POST bodies, i.e. the encrypted-media path
   where the client forwards its file keys (ORISO-Frontend#1072). Exactly 32
   random bytes, base64-encoded:

   ```sh
   kubectl -n <namespace> create secret generic media-scanner-request-secret \
     --from-literal=request-secret="$(head -c 32 /dev/urandom | base64)"
   ```

2. Point the chart at it and switch the scanner on:

   ```yaml
   mediaScanner:
     enabled: true
     requestSecret:
       existingSecret: media-scanner-request-secret
   ```

   The chart refuses to render without that reference rather than inventing a
   secret or accepting one from a values file.

3. Roll out:

   ```bash
   helm upgrade --install caritas ./ -n caritas --create-namespace \
     --wait-for-jobs --timeout 15m \
     -f values.yaml -f secrets.yaml
   ```

   Then verify:
   - `GET https://<domain>/_matrix/media_proxy/unstable/public_key` returns a key
   - an EICAR test file is blocked by ClamAV, not by the MIME allowlist. Follow
     step 5 of the operator checklist below (EICAR inside a DOCX, reason
     `MCS_MEDIA_NOT_CLEAN`, a `clamav: ... FOUND -> block` log line); a plain
     `eicar.com` is rejected by the allowlist first and proves nothing
   - with the scanner scaled to zero, media downloads fail — no silent
     direct-Synapse bypass
   - `GET https://<domain>/_matrix/media/v3/download/...` answers 403

Set `blockDirectMediaAccess: false` only while a client that does not yet speak
the scanner protocol is still in the field, and treat that as a temporary,
noted exception — it reopens the bypass.

## Enabling the AI image check

The vision check sends chat images — potentially from minors, potentially
intimate — to an external provider. It is therefore gated twice, and the chart
enforces both gates by refusing to render:

- `aiCheck.subProcessorAgreementSigned: true` — a signed KDG/AVV sub-processor
  agreement is on record, the provider is listed in the sub-processor
  documentation (ORISO-Admin#734) and zero data retention is active for the
  account (see below). Only the boolean `true` counts, not a string.
- `aiCheck.existingSecret` — the API key exists as a referenced secret under the
  key `api-key`. There is no inline key path.

```yaml
mediaScanner:
  aiCheck:
    enabled: true
    subProcessorAgreementSigned: true
    existingSecret: media-scanner-ai-key
```

**Retention is a setting of the provider account, not of the request.** The
chart can neither switch it on nor prove it. For Mistral,
[zero data retention](https://docs.mistral.ai/admin/monitor-comply/zero-data-retention)
is requested from their support, approved per account and then shown in the
Admin Panel under Privacy. Without it Mistral keeps inputs and outputs for 30
rolling days to monitor abuse
([privacy policy](https://legal.mistral.ai/terms/privacy-policy/)). Check it for
the account behind the API key before setting the gate to `true`. Mistral
documents no HTTP header for this, so the request sends none.

**Model.** The default is `ministral-14b-2512`. Mistral
[retired](https://docs.mistral.ai/getting-started/models/models_overview/)
`pixtral-12b-2409` on 31 December 2025 and names Ministral 3 14B as its
replacement. A retired model means `unavailable` for every picture, so check
the provider's retirement dates when changing `aiCheck.model`.

**Cache time.** With the AI path on, `resultCache.ttl` must be a whole number
with one of the units `ms`, `s`, `m`, `h`, `d`, `w`, `y`, or a number of seconds.
The render fails otherwise.

Switching it on does **not** change the base scanner: `media-scanner` stays
virus-only. It adds the AI path described in the next section, and clients use
that path only in rooms whose Admin switch is on.

The model must answer exactly `SAFE`, `UNSAFE` or `UNSURE` (exact match after
trimming and upper-casing; no substring matching):

| Answer | `ai-check.py` exit | Verdict word |
| --- | --- | --- |
| `SAFE` | 0 | `clean` |
| `UNSAFE` | 1 | `unsafe` |
| `UNSURE` | 3 (cached, blocks) | `uncertain` |
| not asked: the file can not be judged (see below) | 3 (cached, blocks) | `uncertain` |
| provider outage, timeout, non-2xx, bad body, any other answer | 2 (not cached) | `unavailable` |

Every outcome other than `SAFE` blocks the file on this path.

**What is sent.** Only still pictures in JPEG, PNG, GIF or WebP format.
Everything else counts as not judged, never as clean, and stays in the cluster:
other formats (HEIC, AVIF, SVG, PDF, ...), animated GIF, PNG and WebP files (the
model would see a single frame) and pictures that are cut off or broken. PNG
picture data is unpacked and must match the size in the header (up to 1 GiB
unpacked). For JPEG, GIF and WebP only the file structure is checked, because the
image ships no decoder: damaged pixels inside an intact structure are still sent.

**What is removed first.** The provider gets the pixels only. EXIF data (GPS
position, camera, time), XMP, comments, colour profiles, embedded previews and
data appended to the file are dropped before the request; the file the recipient
downloads is unchanged. The EXIF orientation is dropped too, so the model may
see a photo turned on its side.

`ai-check.py` is the single integration point: swapping it for a self-hosted
model changes nothing else in the pipeline.

## Two check paths (ORISO-Frontend#2976)

The AI image check may only apply in rooms whose Admin switch (per Träger and
chat type) is on. The chart therefore offers two independent scanners, and the
recipient's client picks one per room:

| Path | Client setting | Edge URL | Checks |
| --- | --- | --- | --- |
| base | `VITE_MEDIA_SCANNER_URL` | `https://<domain>/_matrix/media_proxy/unstable/...` | ClamAV |
| AI | `VITE_MEDIA_SCANNER_AI_URL` | `https://<domain>/_media_ai/_matrix/media_proxy/unstable/...` | ClamAV, then the AI check |
| verdicts | `VITE_MEDIA_SCANNER_AI_VERDICT_URL` | `https://<domain>/_media_ai/verdict/<server_name>/<media_id>` | read-only |

Both AI URLs are the empty string unless the AI path renders. The ingress
rewrites the `/_media_ai` prefix away. On the AI path the edge forwards only the
two calls the client makes, `public_key` and `download_encrypted`. `download`,
`thumbnail`, `scan` and `scan_encrypted` have no route there, so a media id alone
is not enough to send a file to the AI provider.

**Consent is checked by the client, not by this path.** The scanner does not know
who sent a picture or who agreed. A modified client that can open a picture
already holds its key and can send it here, or anywhere else, without asking. Both paths are fail-closed in the same way, and the direct
Synapse route stays closed by `blockDirectMediaAccess` whichever path a room
uses.

### Verdict endpoint

matrix-content-scanner 1.3.0 answers `403 MCS_MEDIA_NOT_CLEAN` for every
non-zero exit, so the scanner response alone cannot tell a virus from unsafe
imagery, an unsure model or a failed check. On the AI path only, the scan
script therefore records one word per file. The scanner writes each file to
`<temp_directory>/<server_name>/<media_id>` before it calls the script; the
script takes both ids from that path (exactly two segments, server name
`[A-Za-z0-9._:-]`, media id `[A-Za-z0-9_-]`, otherwise nothing is recorded) and
writes the word to `/verdicts`. Recording is best effort and never releases a
file.

**`unsafe` and `virus` are final.** The scanner forgets a result after
`resultCache.ttl` and scans again, and the second scan may answer differently or
fail. A file once judged `unsafe` or `virus` is blocked again with the same word,
without asking ClamAV or the provider, so the app never offers the own-risk
download for it. This holds per media id: a scan of a thumbnail can not replace
the verdict on the full picture, nor the other way round. A false ClamAV alarm
therefore stays blocked on this path until its entry is deleted from `/verdicts`
or the entries are lost (see below).

The verdict binds the app, not the base scanner. That one keeps its own results
for `resultCache.ttl`, so a modified client can still download a file there that
it found clean before a signature update, until that result expires.

A small sidecar (`verdict-server`, the pinned scanner image running the
stdlib-only `verdict-server.py` from the ConfigMap, non-root, read-only root
filesystem) serves it:

```text
GET /_media_ai/verdict/<server_name>/<media_id>
200 {"verdict": "clean" | "virus" | "unsafe" | "uncertain" | "unavailable"}
404 {"error": "unknown"}           no verdict recorded, or older than the TTL
400 {"error": "invalid media id"}  ids outside the patterns above, traversal
405                                any method other than GET
```

Responses are `application/json` with `Cache-Control: no-store`. Entries
older than `resultCache.ttl` are ignored and pruned, except `unsafe` and `virus`. By default
the verdicts live only in the pod (emptyDir): a second replica answers `404` for
files scanned elsewhere, and the client keeps those blocked. A restart also
forgets `unsafe` and `virus`, so the file is judged afresh. To keep the verdicts, name an
existing PersistentVolumeClaim in `aiCheck.verdictClaim`. It must be mountable by
every pod of the Deployment, including the extra one during a rollout
(`ReadWriteMany`, or one node), and writable for group 1000. It holds media ids
and one word per file, no picture data. `unsafe` and `virus` entries are
never deleted automatically.

| Word | Meaning |
| --- | --- |
| `clean` | ClamAV and the AI check passed |
| `virus` | ClamAV found malware |
| `unsafe` | the model answered `UNSAFE` |
| `uncertain` | the model answered `UNSURE`, or the file can not be judged (format, animation, broken) |
| `unavailable` | a check could not be performed (clamd or provider down, timeout, unexpected answer), or the file was empty |

### What the client may do

- `clean`: the AI path already released the file.
- `uncertain` or `unavailable`: the client may offer an explicit own-risk
  download through the **virus-only base path**. That download is still
  virus-scanned and fail-closed.
- `unsafe` or `virus`: never. No own-risk download on any path.
- `404`, or no answer: treat as blocked; do not fall back to the base path.

The verdict only explains a block; it never releases a file by itself.

## Image pins

Both images are pinned by digest, because a rebuilt `latest` in the media path
would change what judges user files without any review.

| Image | Tag equivalent |
| --- | --- |
| `docker.io/vectorim/matrix-content-scanner` | `v1.3.0` |
| `docker.io/clamav/clamav` | `1.5.4` |

When bumping the scanner pin, re-validate `config.yaml` against that release's
`config.sample.yaml` — the upstream schema changes between releases (`server`
became `web`, the Olm pickle settings became `crypto.request_secret_path`).

## Resources

ClamAV needs roughly 1–2 GiB and about a minute to load its signature database.
Until clamd answers, the pod stays out of the service, so downloads fail at the
edge rather than bypassing the scan. The defaults in `values.yaml.default`
(scanner 100m/256Mi request, 512Mi limit; ClamAV 200m/1Gi request, 1 CPU/2Gi
limit) are the floor for that, not a comfortable margin: do not lower the
ClamAV memory limit below 2Gi, or clamd is OOM-killed while it reloads
signatures and every download blocks. A reload of the pinned image under a 2g
limit peaked at about 1.86 GiB without freshclam running; in the pod, freshclam
test-loads each update at the same time. Watch for `OOMKilled` on the `clamav`
container after the daily update and raise the limit if it shows up
(follow-up in ORISO-Helm#672). If clamd dies, the liveness probe restarts the
container.

## Signature updates

The ClamAV image carries the signature database it was built with (the
pinned 1.5.4 digest: `daily` from August 2026). On start, both scanners first
run `freshclam` once against `database.clamav.net` (at most 60 seconds) and only
then start clamd, so a restarted pod scans with current signatures when egress
works. After that, `/init-unprivileged` keeps `freshclam` running with
`FRESHCLAM_CHECKS` (image default: 1 check a day; the chart does not change it)
and clamd reloads after each update.

- **Egress:** the pod needs outbound HTTPS to `database.clamav.net`. Without it
  clamd still starts and scans, but only with the baked-in signatures, which
  get older with every day. Check after a rollout:
  `kubectl -n <namespace> exec deploy/media-scanner -c clamav -- clamdscan --version`
  (and `deploy/userservice -c upload-clamd`) shows the signatures clamd has
  loaded. The date should be recent. The log only shows what was downloaded.
- **Image bumps:** also bump the `clamav/clamav` digest at least once a month
  (new engine, fresher baked-in database). Every bump runs through the EICAR
  proof below in CI before it can merge.
- **Rate limits:** the ClamAV CDN blocks clients that update too often. Keep
  one replica per environment unless there is a measured need, and do not
  restart the pod in a loop.
- **AI path:** `media-scanner-ai` runs its own ClamAV sidecar (same pin,
  same resources), so it also updates on its own and needs the same egress,
  plus HTTPS to the AI provider. With `networkPolicies.namespaceEgress`, the chart adds
  `media-scanner-ai` to `internetPods` while the AI path renders.

## Operator checklist (Dev)

Nothing in this chart rolls out on its own. For each environment:

1. Secret `media-scanner-request-secret` exists in the release namespace (see
   "Enabling it").
2. Switch the scanner on in the values that deploy actually loads. With the
   overlays, `values-dev.yaml` turns it on, and Pre-Dev inherits that because
   `values-pre-dev.yaml` is layered on top of `values-dev.yaml`. Live Dev's
   `helm deploy.txt` loads no overlay, only the hand-kept `values.yaml`: there,
   set `mediaScanner.enabled: true` and the request secret (step 2 of
   "Enabling it") in that file instead of upgrading with `values-dev.yaml`.
3. `kubectl -n <namespace> get pods -l app=media-scanner`: both containers
   ready. If `content-scanner` restarts with `can't open '/data/config.yaml'`,
   the chart predates ORISO-Helm#672; upgrade it.
4. `GET https://<domain>/_matrix/media_proxy/unstable/public_key` returns a key.
5. In a chat, attach a DOCX that contains the EICAR test file as a separate
   part (as the CI test does): it must never open for the other side, and a
   clean PDF opens. Then confirm it was ClamAV that stopped it: the blocked
   request answers 403 with reason `MCS_MEDIA_NOT_CLEAN` (not
   `MCS_MIME_TYPE_FORBIDDEN`), and
   `kubectl -n <namespace> logs deploy/media-scanner -c content-scanner`
   shows `clamav: ... FOUND -> block` for that request. Do not use a plain `eicar.com` or a zip:
   the Dev MIME allowlist rejects them (`text/plain`, `application/zip`)
   before ClamAV runs, so they look blocked even
   when virus scanning is broken. EICAR typed as text into a Word document is
   not detected by ClamAV either.
6. Scale the deployment to zero: attachments stop opening (no bypass). Scale
   back to one.

## Guard

`tests/render_media_scanner_test.py` renders the chart and asserts the four
promises above: off by default, pinned by digest, secrets by reference only, and
fail-closed routing including the AI gate. It also covers the two paths: the
base scanner never calls the AI check, the AI path renders only behind its
gates, and the rendered `scan.py`, `ai-check.py` and `verdict-server.py` are run
against a fake clamd and a fake provider (exit codes, verdict words, a final
`unsafe` or `virus`, unsupported formats, removed metadata, traversal and method checks,
pruning). Run it with `python3` from the chart root; it
needs `helm` and PyYAML.

`tests/media_scanner_eicar_test.py` is the runtime proof (ORISO-Helm#672). It
renders the chart with `values-dev.yaml`, starts the pinned scanner and ClamAV
images with Docker under the rendered pod's users, capabilities, read-only
root filesystem and memory limits (only Synapse is replaced by a local
stand-in, and ClamAV uses its baked-in signatures without updating), and requests encrypted attachments the way the Frontend does:

- a clean PDF and a clean DOCX are released unchanged;
- a DOCX carrying the EICAR test string is blocked with `MCS_MEDIA_NOT_CLEAN`,
  and the log shows ClamAV found it (not the MIME allowlist);
- with ClamAV stopped, a clean file is blocked (fail-closed);
- after ClamAV is back, the same file is released (the outage is not cached).

CI runs it on every pull request; locally run
`python3 tests/media_scanner_eicar_test.py` (needs Docker, `helm`, `openssl`
and PyYAML; about a minute). It never touches a cluster.
