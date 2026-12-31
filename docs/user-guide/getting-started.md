# Your first visit to NodeGarden

Start with the [installation guide](../../SETUP.md) if your Hub is not running.
On the same local network, open [nodegarden.local](http://nodegarden.local)
for the Pi or the address printed by the Linux installer. Wait for
**Open NodeGarden** on the appliance. If startup stalls, note the status
and follow [Troubleshooting](troubleshooting.md).

## Explore without connecting a node

1. On **Welcome to NodeGarden**, choose **Explore NodeGarden**. The **Demo**
   label stays visible while you browse the two example gardens.
2. Open **Terrace Garden**, then **Strawberry Tower**. Select **Reservoir pH A**.
3. Choose **Compare with** and select **Reservoir pH B**. Try another time
   range to see how the two readings differ. On a narrow screen,
   scroll a little toward the top if the controls are covered.
4. Open the bell or the Journal to see the events behind the example readings.

These examples are read-only. They never pair hardware or write sample
records to your Hub. You can look around without completing setup.

## Return to your installation

Select **Demo** to see your options.

**Leave the demo** opens the Hub and checks its current setup status again.
**Start growing** asks for confirmation before opening a blank setup.
Example devices and readings stay in the demo.

If your Hub already has a garden or a configured node, it may open Home
directly. You can still visit `/explore` on that same Hub to see the examples.

## Check your first real reading

Keep the board in sight during setup. Follow the [hardware guide](hardware.md) to confirm the
board and its placement in the setup flow.
Stop if you cannot tell which board you are configuring or if the wiring
guide differs from the hardware in front of you.

- **Setup complete** means the node applied its configuration. A first
  measurement can arrive later.
- **Sensor node** — open the assigned garden and check the channel and
  timestamp of a fresh reading. Check the unit if one is shown.
- **Camera-only node** — check for a new snapshot that opens. This profile
  does not require a sensor reading.

If the result is unclear, check the node in **Hardware** before trying
again. Avoid removing a node as a troubleshooting shortcut. Removal can
permanently delete camera media even if the operation reports an error.

Once data arrives, [monitor your garden](monitoring.md). If you're still
waiting, try the [troubleshooting checks](troubleshooting.md).

[Documentation](../README.md) · [Project overview](../../README.md)
