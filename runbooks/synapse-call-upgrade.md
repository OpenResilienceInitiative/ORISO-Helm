# Synapse security rollout for Dev and Pre-Dev

Track the two environments separately in ORISO-Helm #752 and ElementCall #232.
This changes the two environment overlays only. Follow the [upstream upgrade
notes](https://github.com/element-hq/synapse/blob/v1.167.1/docs/upgrade.md).

## Before each rollout

1. Start with Dev. Record the current image references, running digests,
   pull policies and Helm revision for Synapse, Element Call, the frontend
   and the RTC services. Verify an isolated restore of the database, media,
   signing key and configuration. Let outstanding background updates finish.
2. Check the actual Element Call image provenance for #243 (merge
   `19639b397632579df77e361cba66113adcafa1b2`) or equivalent authenticated
   delayed-event management. A branch name or SDK version alone cannot prove
   this. Verify the embedded host supports the same operation. Run a baseline
   two-person call. Stop if the client fix or baseline is missing.
3. Render the complete release with its real overrides. Both matrix-synapse
   and matrixrtc-bootstrap-token must select the approved 1.167.1 digest.
   Do not layer the older #755 Synapse rebuild over this update. Stop if
   native AVV group policy is active. Its separate storage contract still
   requires the reviewed older image. Never disable it to enable this change.
4. Schedule a maintenance window. Synapse uses Recreate. Apply through the
   environment's normal deployment process, wait for migrations and readiness,
   and verify the actual pod image against the selected platform manifest.

## Acceptance per environment

- Sign in with two test accounts. Send and read encrypted chat both ways.
- In the embedded UI, start and answer a call. Verify both people see moving
  video and hear each other at join, after 30 seconds and after 80 seconds.
  Check authenticated delayed leave restarts succeed without 401 responses.
- Disconnect one browser for ten seconds. Check media returns in both directions.
  Leave, rejoin and verify both directions again. Hang up and check that no
  stale participant remains. Repeat in standalone mode where enabled.
- Record UTC time, digests, test results and a sanitized evidence link.
  Check the gateway for 503s, review migration logs and repeat the image scan.
  Proceed to Pre-Dev only after Dev passes. Repeat every check there.

On failure, stop promotion and isolate writers. Restore the matching pre-upgrade
database, media, keys and release configuration from the verified snapshot if
schema compatibility is uncertain. Account for writes since the snapshot.
Do not rely on an image-only downgrade. Repeat the baseline after recovery.
