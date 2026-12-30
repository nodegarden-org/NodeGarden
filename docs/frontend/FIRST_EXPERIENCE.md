# First setup in the production application

P6.6 candidate, 2026-12-25. This note records the proposed changes to the Alpha onboarding and Overview entry contracts. Previous device qualification applies to the earlier implementation. The design reference remains the accepted P5 build, including OE7.

## Entry and placement

The Python bootstrap page can run without the application. Only its ready state links to the Hub. Retry depends on the existing evidence and bridge. A missing status cannot authorize an action.

The entry gate reads the Hub's setup state. Existing completion markers survive. Entering setup, going back and exploring leave that marker untouched. Creating a garden or provisioning a node changes the Hub's answer through the existing predicate. If both disappear and there is no prior marker, Welcome can return. The P6.10 candidate replaces the P6.6 information page with Explore NodeGarden.

### Explore NodeGarden (P6.10 candidate, provisional O05)

Welcome offers a direct path to the existing setup and a separate document at `/explore`. Each new exploration starts on Home. The capsule identifies the demo on every view. It exposes no installation status. The local view can change, including its theme, but the two example gardens remain fixed. There is no new re-entry menu after setup.

Only the presentation components and static resources are shared. No installation router, queries, WebSocket, device access, mutations, draft recovery or first-reading session runs in this document. The browser may read its theme preference at startup. Theme changes last for the document. Fragments address local objects, channels, the calendar and evidence. History entries retain selection and return focus. Reload and Back restore valid local views. A restored same-document address outside Explore returns to demo Home. An explicitly visited installation document has its own independent history.

The example day ends at 16:00 on 18 June 2026 in Europe/Berlin. The bell, Journal and evidence links share one read-only projection. A trigger requires a matching sample, source, registration and unit. Only a later qualifying reading establishes recovery. Disabling a rule does not. Relative soil moisture depends on the probe scale. A low-water switch has no numeric history and the camera supplies no image or readings.

**Leave the demo** opens `/` with a fresh Hub decision, including its loading and failure states. **Start growing** asks once before opening `/onboarding`. A setup fragment instead presents an explicit exit action and a way back. Neither transition carries an example identifier, submits an operation, sets a completion marker or earns a reward. The owner retains the formal O05 decision.

Onboarding retains both routes. Discovery returns a public registration ID alongside the short node ID. Selection rechecks identity. Meet combines name and placement and requires confirmation of the board. Garden and system creation are explicit, independent writes. Only valid object IDs can be submitted. A tab can recover the name and placement IDs for a reload of the same history entry, registration and board. The user must reconfirm the hardware. Aborting, changing registration or starting a command clears the answers. A request ID only addresses a read.

The sensor journey reuses the Workshop's physical instances, reviewed plan, connection labels and intervals. A changed plan requires inspection again. A fresh Hub observation after the power marker establishes contact. The UI cannot verify physical wiring. The supported camera-only profile requires an explicit choice. Its settings, runtime and stored snapshots are separate observations.

## Commit boundary and recovery

The first setup form validates the complete configuration before one guarded config POST. The optional onboarding envelope carries the request ID, registration, expected identity and versions, board identity, intended placement and, for a sensor, the time of power-up. Under the existing write lock, the Hub rechecks the inputs and stores metadata, configuration, command and request binding together. The request envelope stays on the Hub. Migration 023 binds request and target digests to the command. A checked identical target may reuse the existing command.

After an uncertain HTTP response, read the node configuration with detail=true and onboarding_request_id. Read-only recovery survives completion and restart for as long as the command is retained. A missing receipt leaves the outcome uncertain. No automatic submission follows. A concurrent config_pending directs the user to Hardware to inspect the other operation. A changed wiring plan returns to inspection.

Success requires this registration, target, applied revision and provisioned placement. A matching applied ACK or qualified observation can establish that result. Preserve a historical failure, expiry or superseded status when observation later establishes application. A replaced target cannot succeed. The existing delivery engine owns automatic retries.

### Expiry before first delivery

When the Hub reports `can_retry_setup` for the current expired setup, **Set up again** opens review. Only the final confirmation supplies a fresh request ID and the expired command ID. A reload can recover a receipt but cannot trigger a write. The Hub rechecks the complete setup under its writer lock. Identical settings keep the existing revision and create one linked command. The old command stays expired. A changed configuration follows the usual new-revision path.

For a command created and bound by first setup, the delivery engine records the first attempt durably before calling MQTT. Even a crash during publish leaves evidence that delivery was possible. The `v2:` prefix on a new binding's target digest records that this accounting applied from creation. Earlier bindings remain readable. A new request for an old command cannot upgrade its evidence. Missing proof, any attempted publish or a changed target prevents a blind retry. A sent revision can still be confirmed by the existing qualified observation path.

## Arrival

The assigned garden opens immediately on request. A one-use in-memory handoff observes the new node even in a populated garden. A matching event triggers an inventory read for that channel or a registration-scoped stored snapshot query and image GET. Check the node again before notifying. Measurement events carry the public registration ID and can supply precise reading_time. Snapshot metadata can be filtered by registration_id. Raw signals retain their qualification. An error, an old value or an unavailable file cannot earn the notification. Reload and browser history cannot replay the handoff. Loss of the event or insufficient evidence can suppress this optional notice.

The registered frontend checks are test:first-entry, test:setup-journey and test:first-outcome. Hub coverage includes test_setup_apply.py and test_setup_first_data.py. Appliance tests exercise the standalone page.
