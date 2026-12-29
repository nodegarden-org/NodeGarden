# NodeGarden security policy

## Report a security concern

**Keep sensitive details out of issues, pull requests and public discussions.**
There is no confirmed confidential reporting channel yet.

If you are a supervised tester, use your existing contact with the test
coordinator to ask where to report privately. A message such as “I have a
security concern about the Hub. How can I share it privately?” is enough.
If you have no coordinator, ask a maintainer for a private reporting
method without describing the issue. Wait for confirmation before sharing
technical details. Keep credentials and raw files private throughout.

## Current scope

NodeGarden is preparing for Open Alpha. Only supervised testing is currently supported.
Hardware checks, including updates and recovery, are still open. Publication
requires a separate decision.

- Run a single-user Hub on a trusted local network you control. Restrict
  access to the Hub, nodes, USB ports and storage media. Do not expose
  the Hub, broker or devices to untrusted networks or the public internet.
  Remote access is outside this test scope. Some
  [recovery actions](docs/OTA_HUB_PRODUCT_INTEGRATION.md) do not identify
  the caller.
- Follow the [supervised firmware procedure](docs/user-guide/firmware-updates.md).
  If an update outcome is unclear, keep the device connected and ask the
  coordinator before taking further action.
- Leave cooldown unset on every critical rule, including existing rules.
  See [how to check your rules](docs/user-guide/monitoring.md#check-your-alert-rules).
  A delayed normal reading can hide a fresh critical breach after recovery.

## Protect installation data

Hub SQLite databases can contain **plaintext Wi-Fi passwords, MQTT
credentials and notification tokens**. Hiding a value in the settings API
does not encrypt it on disk. Device provisioning files and images can
carry working credentials too.

Restrict access to database copies, backups, device images, configuration
exports and camera media. Keep raw logs, diagnostic reports and screenshots
private. If a description is needed, [share only the minimum](docs/user-guide/troubleshooting.md#ask-for-help).
Remove secrets, setup codes, names, network details, device identifiers
and private images from any excerpt.

## Contribute safely

Use synthetic data in a [disposable development stack](docs/dev/local-stack.md).
For a read-only tour, use [Explore NodeGarden](docs/user-guide/getting-started.md).
Run database fixtures only in the temporary databases created by the tests.

- Keep local settings in `.env` and out of Git. Use only safe examples
  in the tracked `.env.example`.
- Put firmware development credentials only in the ignored
  `firmware/include/dev_secrets.h`. Development binaries may contain
  those credentials. Never distribute them or use them as the release seed.
- Distributable firmware uses the tracked placeholders in
  `firmware/include/dev_secrets.example.h`. Follow the
  [release security contract](docs/RELEASE_SECURITY_CONTRACT.md).
  Keep private artifacts out of contributions. Building a candidate
  grants no permission to publish it.
