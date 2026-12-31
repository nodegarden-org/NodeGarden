# Install or update node firmware

Firmware is the software on your node. If your board already runs
NodeGarden, start with [hardware setup](hardware.md#find-the-right-board).

Alpha 4 ships ESP32 firmware **0.2.3**, build **`61c2428`**. Supervise the
board throughout installation and updates. Follow any instructions agreed
with your test coordinator.

| Task | Which connection to use |
| --- | --- |
| Install on a new board | Connect the board by USB to the Hub under supervision. |
| Update a working node | Use an over-the-air update over Wi-Fi only for an approved test on an eligible node. |
| Test USB from a computer | **Connected to this computer** uses the browser. This experimental path still needs physical testing. |
| Recover a registered node | Leave it connected. Ask the coordinator to check its identity and any pending update first. |

> [!CAUTION]
> Installing over USB can erase firmware and data. Stop if you cannot
> identify the physical board, if an update may still be running or if
> its outcome is unclear. Keep power and connections in place.

## First installation

1. Connect the assigned new board to the Hub with a USB data cable.
   In setup choose **Connected to your hub**.
2. Select the exact board model and check the **USB port** with the
   coordinator. Confirm **This matches my board** only when you know
   which board is connected to that port.
3. Enter **Wi-Fi network** and **Wi-Fi password** for the agreed 2.4 GHz
   network. Only for a board approved for erasure, choose **Erase &
   install NodeGarden** once.
4. **Firmware installed** confirms the write was verified. Wait for
   **Node ID and board reported**. Match both to the board in front of
   you before choosing **Continue setup**. A short ID alone is insufficient.

If the node doesn't appear, leave it connected and ask for help. Even
if you see **Flash again**, the first installation may have succeeded.

## Review a wireless update

1. In **Hardware**, open the node. From **Overview**, choose **Node info
   and diagnostics**. Note the **Installed build**. Two builds can share
   a version name. Check the build identifier too.
2. Open **Hardware** → **Firmware**. Match **Selected firmware** and
   its build to the approved version for your test. **Ready to update**
   means the Hub considers the node eligible. It does not confirm that the
   update has been installed or that recovery is safe.
3. Select only the agreed node under **Ready to update**. If it's
   under **Other nodes**, read the reason and stop. **USB only**
   does not give permission to erase a board.
4. Choose **Review 1 node**. Check the target and change of version.
   Choose **Not now** if anything changed or the version would go
   backwards. Otherwise choose **Update this node** once. For an
   approved group, check the count and every name before confirming.

## Follow each node to a result

Readings may pause. Keep the Hub and node powered and connected.
Use **View update** when available in **Node info and diagnostics**.
Check each node separately, even when the Hub accepted a group request.

- **Requested** means the Hub accepted the request. **Updating** can
  appear while the node is still waiting to receive it.
- The node downloads the firmware and restarts. Finishing the transfer
  or coming back online is only part of the process. The Hub still
  checks the new software. You may not see every step.
- Look for **Firmware updated** and **Confirmed by your hub** for this
  update. Check **Now running** when shown and verify the expected build
  under **Installed build**. Look for fresh readings or a new snapshot.

<details>
<summary>What does Phase mean under Technical details?</summary>

On an individual update, **queued** means waiting. **dispatched** records
an attempt to send the request. The node may not have received it.
**downloading** means the node accepted the request. **installed**
means the node reported writing and verifying the firmware. A restart
into it is still unconfirmed. At **verifying**, the Hub has heard from
the new firmware and is checking that the node stays healthy.
**succeeded** records confirmation.

</details>

## When to stop

> [!WARNING]
> If the Hub stops answering, the display may be showing old information.
> **Outcome unknown** leaves the result unresolved. **Closed without a
> result** ends the record without confirming installation. In either
> case, don't repeat the request or switch to USB.

**Rolled back** means the node returned to the previous software.
**Update failed**, **Declined by the node**, **Never sent** and
**Cancelled** also end without a successful installation by this
request. Record the message and [ask for help](troubleshooting.md#ask-for-help).

**Reconnect to your hub** can register the node again and close an
unresolved update. **Reinstall over USB** targets a registered node
through the Hub and can erase it. Its extra identity checks are limited.
Ordinary USB installation and browser USB lack those same checks.
Leave these recovery actions to the coordinator, even if you see
**Needs a USB reinstall** or **Update counter used up**.

[Documentation](../README.md) · [Hardware](hardware.md) · [Troubleshooting](troubleshooting.md)
