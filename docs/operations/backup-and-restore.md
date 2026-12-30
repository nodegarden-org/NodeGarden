# Back up and restore a NodeGarden Hub

Use this guide before a supervised upgrade or a recovery rehearsal. Schedule
downtime. **Keep the original intact and restore only into isolation.**
There is no single Hub snapshot, automatic downgrade or qualified return to
service. A green health check cannot establish that the right data survived.

An **application backup** pairs the stores below with the software and
configuration that wrote them. A **host image** also captures the OS, accounts,
network identity and boot automation on the imaged media. It can miss external
mounts and can start a second Hub on boot. **Operational recovery** also needs
the devices' surviving state, a record of actions since the backup and a
controlled handover to one Hub. Neither copy can undo a flash, a deletion
on another system or a delivered notification.

## Identify the installation

Work privately on the authorized host. In the installed project directory,
check `.env`, the actual Compose files, project name, Docker context and any
shell or service overrides. The [installer](../../install.sh) takes
`NODEGARDEN_BASE` from its environment, defaulting to `/opt/nodegarden`.
The [Compose file](../../docker-compose.yml) has the same default. They do
not discover a custom installation for you.

Use `docker compose config --quiet` to check the model, then review
`docker compose config` locally and compare each bind source with the
running containers' mounts. Keep expanded output private. Stop on a different
project, an unexpected override, a missing mount or an unexplained empty
directory. Never substitute the checkout's [development stack](../dev/local-stack.md).
The host's `/dev` is device access and must stay out of the backup.

Record the UTC maintenance window, last accepted writes, known gaps, pending
work and expected node, garden and media counts. Save representative recent
and older readings with their times, series and units. Reserve enough private
space for a complete set, a separate working copy and database growth.
Protect copies in transit and at rest, restrict access and keep an independent
copy off the Hub. Test access to that copy before changing the source.

## What belongs together

The seven paths below are relative to the verified base. Keep the same
container paths on restore. Preserve numeric owners, groups, modes and any
access rules. Record checksums and sizes in a protected inventory.

| Host path | What to keep and why | Restore check |
| --- | --- | --- |
| `data/sqlite` | A consistent `nodegarden.db` snapshot. Includes registration generations, settings, calibration, commands, alerts, Journal, media indexes, credentials and OTA authority. Treat as secret. | Check schema, integrity, identities and pending work before startup. |
| `data/influxdb` | Measurement history, metadata, retention policies and aggregates at `/var/lib/influxdb`. Preserve the database as described below. Readings can reveal private routines. | Compare raw and historical series, policies, continuous queries and last samples. |
| `data/mosquitto` | The cleanly stopped broker's entire persistence store at `/mosquitto/data`, including retained messages, sessions and queued traffic. Treat payloads as private. | Match broker version and configuration. Review replay risk before any Hub connection. |
| `config/mosquitto` | Save `mosquitto.conf` and any approved local changes. Protect the derived `password_file` like a credential. | Restore the configuration. Init regenerates the file from the matching SQLite secrets. Verify owner, mode and broker authentication. |
| `data/snapshots` | Stored private JPEGs matched to `camera_snapshots` and their generation. | Map `/data/snapshots` to the restored bind. Check paths, sizes, recorded SHA-256 where present and sample images. |
| `data/timelapse` | Completed private MP4s matched to `timelapse_assets`. Retain lease and job state in SQLite. Source photos may already have expired. | Check `/data/timelapse` paths, sizes and playback of completed files. |
| `data/firmware` | Preserve the whole stopped store at `/data/firmware`, including older artifacts, manifests, generations, `current.json` and any legacy records. Private builds may contain credentials. | Verify both the published generation and every bound artifact, even if a newer version is now current. |

Also preserve these records with the set.

- **Deployment.** Save the installed `.env` including custom keys, Compose
  files and service overrides. Record installation mode, base, runtime IDs,
  time zone, bindings, broker port, `HUB_ADDRESS` and `HUB_BASE_URL`.
  Verify them against the intended host. Network identifiers and local
  overrides can be sensitive. Never substitute `.env.example`.
- **Software.** Retain the exact authorized Hub and frontend pair, installer
  or appliance payload, `VERSION`, effective `NODEGARDEN_VERSION`, source
  revision, platform and image IDs or digests for all services. Record how to
  retrieve the same bytes privately. Keep available release manifests and
  checksums. Check the Hub image's `/app/firmware_targets/esp32/target.json`,
  bootloader, partition table, initial OTA data and bundled release against
  that build. Recreate containers and static UI assets from verified images.
  A version string alone cannot identify a build.
- **Host.** Retain `.uninstall-state` as a change record and preserve
  `.hub-seed-provenance` where present with its matching `.env`. Check for
  pending seed changes. Record accounts, LAN addressing, time service, USB
  permissions and, for an appliance, the image, network profiles and state
  under `/var/lib/nodegarden-appliance`. Protect the Wi-Fi profile separately at
  `/etc/NetworkManager/system-connections/nodegarden-wifi.nmconnection`.
  Keep it root-owned with mode `0600` and retain the matching country
  record under `/var/lib/nodegarden-appliance/wifi/`. Stop on a pending
  country change or unresolved journal. Do not replay boot-partition
  provisioning inputs or their temporary files.
  Review these against the target host. Never transplant a completion marker
  or reuse `.appliance-network` or `/run` status as proof of readiness.
- **Separate records.** Preserve necessary incident and qualification
  evidence unchanged and privately. Logs, reports, release archives and
  installer `.bak` files cannot reconstruct application state. SQLite can
  contain plaintext MQTT and Wi-Fi passwords and notification credentials.
  Never attach raw databases, provisioning images or reports to an issue.

Before [removing a node](../user-guide/troubleshooting.md#i-want-to-replace-or-remove-a-node),
preserve its media and matching database records. Files can disappear
before registration removal completes, even if the operation fails.
Re-registering the node cannot bring those files back.

## Capture a consistent set

1. **Stop new work.** Coordinate with the tester. Reconcile pending setup,
   configuration, calibration, USB, OTA, camera jobs and notifications.
   If a device may be flashing or an outcome is unknown, keep the evidence
   and stop the planned change. Do not interrupt power or retry the action.
   Arrange for no external writers, reconnects or automatic restarts during
   maintenance, including appliance convergence.
2. **Quiesce the stack.** With the project verified, block device and user
   traffic, allow ingestion to settle and stop `nginx`, then `fastapi`, then
   `mosquitto` gracefully with `docker compose stop` for each service.
   Check `docker compose ps -a` and logs for clean exits, including init.
   Stop if a service was killed, restarts or still has a writer. Keep InfluxDB
   running only for its database export. There is no cross-store transaction.
3. **Export history.** For the shipped `influxdb:1.8.10`, use the matching
   [InfluxDB 1.x portable tools](https://docs.influxdata.com/influxdb/v1/administration/backup_and_restore/).
   Inside the InfluxDB container run `influxd backup -portable -db nodegarden DIR`
   with a fresh private destination outside the data directory. Copy the whole
   result out of the container before removing or recreating it. Check the exit
   status, manifest, metadata and shards. Account for writes still in cache or
   WAL and for retention and continuous queries. Verify the newest expected
   samples in a trial restore. Stop InfluxDB cleanly. Keep the entire stopped
   directory, including metadata, data and WAL, as an additional same-version
   safeguard. A live directory copy is unsafe. Never mix raw files into a
   portable restore.
4. **Snapshot SQLite.** With writers stopped, preserve the closed directory
   including any `-wal` and `-shm` companions together. Never separate a
   database from its [WAL](https://www.sqlite.org/wal.html). On a private
   working copy use the [SQLite backup API](https://www.sqlite.org/backup.html)
   to produce a standalone snapshot. For example, with Python 3, set `source`
   and `destination` to absolute `pathlib.Path` objects in private storage.

   ```python
   import sqlite3
   from contextlib import closing

   if not source.is_file() or not source.stat().st_size or destination.exists():
       raise ValueError("Check the input and use a new snapshot path")
   with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as db:
       with closing(sqlite3.connect(destination)) as snapshot:
           db.backup(snapshot)
   ```

   Treat any error as an incomplete copy. Open the snapshot separately and
   require `PRAGMA integrity_check` to return only `ok` and
   `PRAGMA foreign_key_check` to return no rows. Record all versions from
   `schema_version` in order.
5. **Finish the set.** Copy the other stopped stores and records above.
   Preserve any staged camera files ending in `.ngrm_` plus an ID together
   with the matching database. The Hub needs both for [removal recovery](../api_endpoints.md#registration-removal).
   Do not count `.partial` or `.tmp` media as completed. Never repair a
   firmware pointer by hand. Compare file counts, checksums, ownership and
   permissions after transfer. Preserve one untouched set. If the source
   resumes, record all newer writes, deletions, deliveries and device actions
   before considering any future handover.

## Rehearse recovery in isolation

1. Use a separate offline host or VM with no route to nodes, the original
   broker, cameras, external notification services or the internet. Disable
   automatic startup and device passthrough before attaching a copy. Use
   distinct paths and a separate Docker project. Bind test ports to loopback
   only and block outbound traffic too. Never let two copies serve the same
   identity. If isolation cannot be enforced, stop here.
2. Start from the saved software versions and empty target paths. Verify
   checksums before extracting. Restore the standalone SQLite snapshot as
   `data/sqlite/nodegarden.db` without old sidecars. Leave `data/influxdb`
   empty for step 5.
   Restore the other stores to their mapped paths. Check that the intended
   `PUID:PGID` can traverse, read and write the required mounts.
   Check mode `0600` on `.env` now and on `password_file` after init.
   Keep the appliance seed record root-owned
   and private. Review any UID or GID change before mapping it. Never apply
   world-writable permissions to make a check pass.
3. **Inspect SQLite before services run.** Repeat both integrity checks and
   compare migration numbers with the saved list and the matching
   [migration files](../../hub/nodegarden/init/migrations/). Stop for an
   unknown, missing or newer schema. Compare `nodes.registration_generation`,
   `node_lifecycle_history`, configuration revisions and recovery state.
   Require active `node_shared` and `hub_internal` roles and their matching
   active `hub_secrets` entries without displaying values. Stop on gaps.
   Check OTA requests, operations, events, sessions, admissions and
   receipts. Preserve every unresolved state
   (`queued`, `dispatched`, `downloading`, `installed`, `verifying`
   or `unknown`). Neither USB reinstall nor deleting rows resolves
   uncertainty.
4. **Quarantine every restored node before Hub startup.** On the writable
   rehearsal copy, use the matching Hub Python environment and its runtime
   account. Confirm the absolute database path exists and contains the
   expected registrations first. Run the
   [restore command](../../hub/nodegarden/ota/session.py)
   `python -m nodegarden.ota.session quarantine --db PATH` with that path.
   This changes OTA authority. It is not automatic. Verify coverage directly.
   The following query must return no rows.

   ```sql
   SELECT n.node_id
   FROM nodes AS n
   LEFT JOIN ota_node_authority AS a ON a.node_id = n.node_id
   WHERE a.node_id IS NULL OR a.fence IS NOT 'quarantined'
   ```

   Cross-check node counts too. Stop on missing authority, an incompatible
   schema or command failure. Quarantine does not isolate ordinary commands,
   network traffic or notifications. Keep the network blocks in place.
5. Restore history **before init**. Run only the same InfluxDB version on an
   empty isolated data mount. Check that `nodegarden` does not exist. Make the
   export accessible inside that container and run
   `influxd restore -portable -db nodegarden DIR`. Stop on collision or error.
   Compare `SHOW RETENTION POLICIES ON nodegarden`, `SHOW CONTINUOUS QUERIES`,
   sample counts and timestamps with the inventory. Check `rp_raw` and
   `rp_downsampled` across the saved ranges. A surviving alert alone does
   not prove a reading was persisted.
6. Match each `ota_operations.artifact_sha256` to
   `artifacts/<sha256>/firmware.bin` and its `manifest.json`. Recompute
   SHA-256 and length. Compare the version and build hash labels with
   the recorded operation binding.
   Follow `current.json` to its generation and check that pair independently.
   Check the recorded board profile and target policy against the release
   target. An upload's name or digest cannot establish hardware compatibility
   or provenance. Stop on conflicts, missing bytes or a degraded store.
7. Review queued broker data, pending actions and media against the inventory
   before a controlled isolated start. Init can migrate SQLite, update board
   profiles, bootstrap credentials and change InfluxDB setup. Hub startup can
   make some commands retryable, expire others, remove temporary files,
   fail interrupted renders and seed an empty firmware store. Inspect
   unexpected differences before proceeding. Check init exit 0, all four services, `/api/health` reporting
   `healthy`, the actual version pair and the freshly reloaded UI. Verify
   history, registrations, camera files, alerts and `GET /api/ota` again.
   Review `GET /api/ota?library=true` for compatibility and
   `GET /api/ota/retention` for missing retained artifacts.
   Require broker authentication and no unexpected replay or external delivery.

## Before any reconnect

Keep the rehearsal offline. Reconcile post-backup changes and the state
surviving on each physical device with the operator. An older database can
lose evidence and regress counters. Never infer success, lower counters or
clear a fence by editing the database. A separately authorized handover must
retire the old Hub first, verify the stable advertised addresses and control
which devices can reconnect. A qualifying [operator re-anchor](../OTA_HUB_PRODUCT_INTEGRATION.md)
opens a new generation, can close older work without proving its outcome and
queues configuration for delivery. A stored `live` session cannot prove
fresh contact after restore. Check new device evidence and the intended
configuration first. Stop on a refusal or ambiguous device identity.

## Evidence and limits

- **Implemented** are the individual stores, init steps, OTA quarantine and
  identity checks. The sequence above is an operator rehearsal plan.
- **Demonstrated locally** with synthetic data were a fresh SQLite schema,
  a WAL-aware snapshot, an isolated populated 020 → 025 migration,
  quarantine and preservation of a queued operation bound to older firmware
  while another generation was current.
- **Still open** are full multi-store recovery, broker replay, notification
  isolation, media and retention behavior on a restored stack, physical
  device reconciliation and cutover. The P7 handoff (private record)
  requires separate fresh and upgrade checks, restart and rollback rehearsal.
  Escalate gaps to the test coordinator before proceeding.
