# NodeGarden documentation

Start with the task you have in front of you. The links below lead to
guides, implementation references and the decisions that govern testing.

## Using a test Hub

- **[First visit](user-guide/getting-started.md)** covers the example
  gardens, leaving the demo and confirming the first real reading.
- **[Hardware](user-guide/hardware.md)** helps you identify your board,
  follow the wiring plan and check your first reading or snapshot.
- **[Monitoring](user-guide/monitoring.md)** shows how to compare readings,
  check alerts and look back at changes in the Journal or camera history.
- **[Firmware updates](user-guide/firmware-updates.md)** explains which
  method to use with the coordinator and how to confirm each result.
- **[Troubleshooting](user-guide/troubleshooting.md)** starts with the
  problem you see and suggests safe checks before asking for help.
- **[Installer modes](../SETUP.md)** explains what the installer changes
  on a shared Linux host or a dedicated appliance. For a supervised test,
  follow the instructions supplied with the assigned image.
- **[Backup and restore](operations/backup-and-restore.md)** explains what
  to save before an upgrade and how to test recovery in isolation.
- **[Critical alerts](user-guide/monitoring.md#check-your-alert-rules)** explains
  why cooldown must stay unset on every critical rule, including existing
  rules. Check the reading and timestamp after reconnecting.

For help with an uncertain update, keep the device connected and record
the displayed state. Ask the test coordinator before retrying or erasing a
board. Share a redacted description. Database copies, device images and
diagnostic files can contain credentials.

For help, bug reports or Alpha feedback, see [Support](../SUPPORT.md).
For security concerns, read the [security policy](../SECURITY.md)
before sharing any details.

## Working on the software

| Task | Starting point |
| --- | --- |
| Understand the system and its data flows | [System architecture](development/architecture.md) |
| Change a screen | [Frontend development](../frontend/README.md) and [screen contracts](frontend/README.md) |
| Rebuild an isolated development stack | [Local Compose workflow](dev/local-stack.md) |
| Trace a request or measurement | [HTTP API](api_endpoints.md), [MQTT messages](MQTT_CONTRACT.md), [Hub code](../hub/nodegarden/) |
| Inspect storage | [SQLite](sqlite_files.md), [InfluxDB](influxdb_measurement_design.md), [camera media](CAMERA_RUNTIME_CONTRACT.md) |
| Check hardware definitions | [Board profiles](ARCHITECTURE_HAPPY_PATH.md#board-profiles), [sensor recipes](SENSOR_RECIPE_CONTRACT.md), [wiring planner](WIRING_PLANNER.md) |
| Understand a firmware build | [Firmware source](../firmware/) and [build and credential rules](RELEASE_SECURITY_CONTRACT.md) |
| Exercise MQTT with simulated nodes | [Node simulator](../tools/nodesim/README.md) on a dedicated test broker |
| Submit a change | [Contribution guide](../CONTRIBUTING.md) |

The technical references include earlier development stages. For over-the-air
updates, check the [controlled V1 eligibility rules](OTA_HUB_PRODUCT_INTEGRATION.md#1-what-changed).
An accepted request still needs a confirmed result for each device.

## Image testing and release status

Read the [current testing limits](../SECURITY.md#current-scope) and the
[Wi-Fi requirements](distribution/APPLIANCE_WIFI_ONBOARDING.md#21-post-implementation-physical-qualification-gate)
before testing a Raspberry Pi image. Hardware results apply only to the tested build.
A successful private build does not authorize publication.

The public development history will start with the Open Alpha source snapshot.
References to earlier test reports and issue numbers describe the private development period.

[Back to NodeGarden](../README.md)
