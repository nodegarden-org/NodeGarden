# Troubleshoot your test installation

Start with what you can see. Keep the message on screen and note the
time. If a [firmware update](#an-update-stopped-or-the-node-did-not-return)
might be running, check that first.

| What happened? | Where to start |
| --- | --- |
| I can't open NodeGarden | [Hub startup](#the-hub-will-not-open) |
| A node is missing or offline | [Find the node](#my-node-is-missing-or-offline) |
| I see no data or an odd value | [First reading](#setup-finished-but-i-have-no-readings) · [Wrong value](#a-value-looks-wrong) · [Stale data](#readings-have-stopped) |
| An alert surprised me | [Check the event](#an-alert-does-not-match-the-reading) |
| I can't see the camera | [Snapshots and live view](#the-camera-shows-no-new-picture) |

## The Hub will not open

Check that your phone or computer is on the test network and that you
opened the address supplied for this Hub. If the startup page says
**Getting things ready** or **Checking in with your hub**, leave the
Hub powered and wait for **Open NodeGarden**.

**Waiting for a connection** means the appliance still needs a network
connection. For a wired Hub, check that the network cable is in place.
If the status is unavailable, progress stalls or the link won't open, record
the message. Ask for help before restarting or changing network settings.

## My node is missing or offline

- **Nothing has announced itself** — check that the prepared node has
  power and uses the agreed 2.4 GHz network. Look in **Hardware** in case
  it is already registered. With current firmware, a new node waiting
  for setup repeats its announcement every minute. Leave it powered,
  wait a minute once the Hub responds, then use **Check again**.
- **Offline** — open **Node info and diagnostics** from the node’s
  **Overview** and check **Last contact**. If several nodes stopped
  together, check the Hub connection first.
  Look for a new contact time, then a new reading.

If the node stays missing or you cannot match its ID and board, stop
and [ask for help](#ask-for-help). Leave its registration in place.

## Setup finished but I have no readings

**Setup complete** confirms the settings. Open the assigned garden and
check **Measurements** after the chosen reading interval. Look for the
right system, node and channel. Check **Hardware** before trying setup
again. For a camera-only board, expect a [stored picture](#the-camera-shows-no-new-picture).

If the first reading is overdue or failed, tell the coordinator which
channel is affected. Don't change wiring while the board has power.

## A value looks wrong

Check the measurement name, unit, time and location. Two probes on the
same tower can report different values. Check which probe is which.
For an uncalibrated reading, review [calibration](hardware.md#check-the-result)
with the coordinator. If the value still looks implausible, verify it
independently before changing nutrients or adjusting a limit.

## Readings have stopped

Compare the last sample time with **Last contact**. If contact is newer,
check whether just one channel is overdue. If the chart looks empty,
check the time range and reopen the measurement once the Hub responds.
A gap alone can't tell you what happened to the plants. If no new
sample appears, report the two times and which channels still update.

## An alert does not match the reading

Open the bell. Compare **Reading at last trigger** with the latest
measurement and check which rule applied. The value may have changed
since the alert. **Recently closed** can include a rule change.
Check the day and filters in the **Journal** for earlier events.

> [!WARNING]
> After a reconnect, an older normal reading can hide a critical problem.
> Check the time and confirm a fresh value independently. During this
> Alpha, **Cooldown seconds must stay empty on every Critical rule**,
> including existing ones. [Check the rules](monitoring.md#check-your-alert-rules)
> and report any mismatch that remains.

## The camera shows no new picture

On the node's **Overview**, choose **Open camera and image history**.
Check the time of **Latest snapshot**. An older stored picture can still
open when the camera is offline.

- For a new picture, stop live view first. If the camera is ready,
  choose **Take snapshot** once. Wait for **Snapshot saved** and open
  the new image. If saving fails, record the message.
- If live view is unavailable, check the node's status and whether
  someone else is watching. Only one viewer can use it at a time.
  Once the other viewer has stopped, choose **Try live view again**
  if offered.

Ask for help if the camera fails to start or you still can't open a
new image. A working live view alone doesn't confirm storage.

## An update stopped or the node did not return

A restart can interrupt readings. Keep the Hub and board connected,
check whether the Hub is answering and open the update for that node.
Compare the result and build with [the expected confirmation](firmware-updates.md#follow-each-node-to-a-result).

If progress stalls, the node stays offline or the result is unclear,
stop and contact the coordinator. Don't disconnect, retry, erase or
register the board again.

## I want to replace or remove a node

> [!CAUTION]
> **Remove from Hub** permanently deletes snapshots and time-lapses
> once the registration ends. Never use it to fix a connection.

Confirm the board and save any pictures or videos you need first. If a
request times out, refresh Hardware and check the node before trying again.

- **Last removal stopped** means that attempt permanently deleted no
  camera files. Check storage and your saved copies before trying again.
- **Camera recovery pending** means files may be temporarily unavailable.
  Keep storage connected and contact support. Do not repeat removal.
- **Camera cleanup pending** means the registration ended. The Hub retries
  cleanup automatically. Registering a replacement cannot recover the media.

## Ask for help

Give your test coordinator a short description. If you have no coordinator,
see [Support](../../SUPPORT.md) for help and reporting options.

- What you expected, what you saw and approximately when it happened.
- The board model and software version if visible.
- The steps just before the problem, without private details.
- If useful, a cropped screenshot with names, network details, device
  identifiers and anything private covered.

Keep passwords, setup codes, device setup data and keys private. Don't
send database copies, device images, configuration exports or raw logs.
They can contain credentials.

[Documentation](../README.md) · [Hardware](hardware.md) · [Monitoring](monitoring.md) · [Firmware updates](firmware-updates.md)
