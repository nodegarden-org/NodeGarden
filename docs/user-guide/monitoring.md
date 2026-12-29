# Monitor your garden

Start on **Home**. Pick a garden, check what needs attention and follow
the reading back to the time it changed.

> [!WARNING]
> During the supervised Alpha, leave **Cooldown seconds** empty on **every
> Critical rule**, including existing ones. After a reconnect, an older
> normal reading can arrive late and hide a new critical reading. Even a
> green status can be misleading. Check the timestamp and confirm a fresh
> reading independently before acting. [Check your rules](#check-your-alert-rules).

## Does anything need attention?

Use the dots on Home to switch gardens. Check the bell too, especially
on a small screen. A critical finding can belong to another garden.

- **Critical** or **Needs attention** — open the garden and follow the
  finding to the affected system or node.
- **All good** — the assessed readings show no current problem. Some
  measurements may have no limits set.
- **Not assessed** — there is no assessment to rely on yet.

Open the garden illustration. In **Overview**, a node can belong to a
system or directly to the garden. Choose **Measurements** at garden,
system or node level to narrow down what you see.

## Can I trust this reading?

Check the channel, unit and time together. An online node can still
have an overdue reading. **Last contact** tells you when the Hub heard
from the node.

| What you see | What to check |
| --- | --- |
| Within configured limits | The reading meets the limits that apply to it. Check its age too. |
| Limit breached | Check the reading against the named rule, even if no alert is open. |
| Open alert | Compare the reading at the last trigger with a fresh reading. |
| No applicable limits | You can follow the value without a judgement about its range. |
| Waiting for the first reading | No sample yet. Allow for the reading frequency you chose. |
| Reading overdue | An expected sample is late. Even the first one can be overdue. |
| Reading failed | Check which sensor failed. A dash is never a measured zero. |
| Offline | The node is unavailable. Any last known value may be old. |

Missing data cannot tell you that a problem has cleared. If the time
stops advancing, see [stale readings](troubleshooting.md#readings-have-stopped).

## When did it change?

1. Open a numeric measurement and choose **Chart**. Start with **24h**
   for an overnight change. Use **7d**, **30d** or **All** for a longer
   view of the history the Hub still has.
2. For a closer look choose **Custom**, set **Start** and **End**, then
   **Apply window**. Check whether the chart shows individual readings
   or averages. A short dip can disappear in an average.
3. Choose **Compare with** and a second channel in the same view.
   Check both scales when the units differ. Use **Both channels as a
   table** to check the values. A gap in the chart gives you no reading
   for that interval.

> [!TIP]
> Try the [read-only demo](getting-started.md#explore-without-connecting-a-node).
> Open **Terrace Garden** and **Strawberry Tower**. Compare **Reservoir pH A**
> with **Reservoir pH B**. The lines already differ at the start. Switch
> from **24h** to **6h** in the demo to see how the gap changes.

## What set off the alert?

Open the bell and expand an **Active** alert in **Attention**. **Since**
marks the start of the episode. **Reading at last trigger** can differ
from the latest reading. Check the limit, then use **View measurement**
or **View node** when offered.

**Recently closed** shows a short history. **Closed when rule changed**
doesn't tell you that the plants' conditions improved. Use **Alert history**
to look further back in the Journal.

## Check your alert rules

1. Open the bell, then **Alert settings** → **Global rules**. In **All rules**,
   check the rules that apply to your garden, system and nodes as well
   as those that apply everywhere. More than one rule can apply.
2. Use the pencil to edit each **Critical** rule. Expand **Advanced**.
   Clear **Cooldown seconds** completely. Zero is invalid. Choose
   **Save rule** if you changed it, then reopen it to check. Include
   disabled rules too. If you can't verify the change, ask the coordinator.
3. To add a limit, choose **New rule**. Check where it applies, the
   measurement, condition, value or range and severity. Pick limits for
   your own plants and equipment. Check **Advanced** again whenever
   you change the severity to **Critical**. Choose **Create rule**.

## What happened before the change?

In an expanded alert, open **Technical information** → **Episode in
Journal** when available. Or choose **Journal** and select the day.
Check the Hub's time when comparing events with the chart. Use **All**
to see your own notes alongside alerts. **Manual** and **Alerts** narrow
the list.

After a nutrient change, choose **Add entry**. Give it a title, check the
time and use **Context** to identify the garden or system. Save and check
that the entry appears on the expected day. Next time the pH shifts,
you can check how soon it followed that change.

## Check growth with a camera

On the camera node's **Overview**, choose **Open camera and image history**.

- **Latest snapshot** shows a stored picture. Check its time or browse
  **Snapshot history**. For a new picture choose **Take snapshot**,
  wait for **Snapshot saved** and open it.
- **Start live view** opens a temporary view for one viewer. Use **Stop
  live view** before taking a snapshot. A live image doesn't confirm
  that a picture was saved.
- **Create timelapse** uses stored pictures. Choose **From** and **To**,
  then **Start render**. Look under **Timelapses** for **Play** once
  the video is ready.

[Documentation](../README.md) · [Hardware](hardware.md) · [Troubleshooting](troubleshooting.md)
