# Connect your first node

The **Hub** is the Raspberry Pi 4 that keeps your garden records and serves
the pages you open in a browser. A **node** is an ESP32 board near your
plants. It sends readings from sensors or pictures from a camera to the Hub.

## Check your kit

During supervised testing, use the running Hub, board and parts assigned by
your test coordinator. Open the Hub on the same trusted local network.
The node needs 2.4 GHz Wi-Fi and a wired power supply for first setup.
For a new board, have a USB data cable ready.
Use the supplied sensor and interface parts or the assigned camera module.

<p align="center">
  <img src="../../frontend/public/illustrations/192/board.esp32-devkit-30.webp" width="104" alt="ESP32 DevKit 30-pin">
  <img src="../../frontend/public/illustrations/192/board.esp32-cam.webp" width="104" alt="ESP32-CAM AI-Thinker">
</p>

These pictures help you recognise a board family. Use the markings on the
board to identify it and the wiring plan in setup to connect it.

| Board in setup | What to look for |
| --- | --- |
| ESP32 DevKit | 15 pins per side for the 30-pin model, 19 for the 38-pin model. Both take sensors. |
| DFRobot FireBeetle 2 ESP32-E | DFRobot logo and a battery socket underneath. Sensor board. |
| ESP32-CAM AI-Thinker | Camera ribbon socket and a memory card slot. Camera only. USB installation needs a separate adapter. |

> [!IMPORTANT]
> Setup can list boards and sensors that still need physical testing.
> Stop if the model, parts or markings differ from your assigned kit.
> Ask the coordinator before substituting anything.

## Find the right board

1. Choose **Start growing** on Welcome or **Add node** in **Hardware**.
2. For a prepared board, choose **Already running NodeGarden**. For a
   new board, follow [first installation](firmware-updates.md#first-installation)
   with the coordinator, then return here.
3. On **Find your node**, match the **Node ID** to the physical label
   or installation record and check the model. Use **Identity details**
   if two boards look alike. Signal strength cannot identify a board.
4. If you see **Board not reported**, select the exact model on **Meet
   your node**. Stop on any conflict. Choose **Yes, it matches** after
   checking the board. Give it a name, such as *Tower reservoir*.
5. Choose a garden. Add a system if the node belongs to a particular
   growing setup, such as a tower. **Create garden** and **Create system**
   save immediately. Check the list before creating another.

## Choose what to measure

On a sensor node, select **Choose what to measure**. Pick a measurement
and match the equipment shown to the part in your kit. Use **Explore
more measurements** for additional choices. Select **Confirm sensor**
when the part matches or **Mine looks different** if it doesn't.

A channel is one reading you can follow. A single BME280 can provide air
temperature, humidity and air pressure. Check the channels listed for
that sensor. Use **Add another sensor** when offered to add a second physical part.

<details>
<summary>Which other parts might be in my kit?</summary>

- A three-wire DS18B20 measures water temperature. A float switch reports
  whether the water is low.
- A pH or electrical conductivity (EC) probe needs the matching interface
  board. Check both pieces against the choice on screen.
- A BH1750 measures light. A capacitive probe measures soil moisture.
- A BMP280 can be detected but cannot supply humidity. Ask for help if
  you expected the three readings from a BME280.

</details>

For a camera node, use **Set up the camera**. Check the camera status
and use **Adjust camera settings** if needed. Choose **Continue to review**.
You can skip the sensor wiring section below.

## Follow the wiring plan

1. On a sensor node, choose **Continue to wiring**. When you see
   **Disconnect your node**, disconnect all power, including USB.
2. Match the board orientation, part and labels at both ends of each
   connection. Select **Connected** only after checking that step.
   **Full plan** shows how the connections fit together.
3. Check the whole assembly at **One last look**. If a label is missing
   or the plan has changed, leave power off and ask for help.
4. Confirm **Everything is checked**. Restore power when prompted, choose
   **Power is back on** and wait for the same node to come back online.

## Check the result

At **Ready to grow**, check the name, garden, system and **Reading frequency**
or **Capture frequency**. Review the channels or camera settings, then
choose **Set up my node** once.

If you see **Setup expired before delivery**, check power and connectivity.
Choose **Set up again**, review the board and settings, then choose
**Set up my node**. You can keep the same reading or capture frequency.
If the Hub is unsure whether the node received the settings, reconnect
the node and check its status in **Hardware** before continuing.

**Setup complete** confirms the settings were applied. Check what arrives next.

- **Sensor** — choose **Go to my garden**. Find the expected channel,
  check the unit if shown and look for a new timestamp.
- **Camera** — open **Camera view** and open a newly stored snapshot.
  A camera-only node has no sensor reading to wait for.

For an uncalibrated probe, open the node's **Configuration** and find
**Calibration & scaling**. Use **Calibrate** for pH or EC and **Set moisture
range** for soil moisture with the coordinator. Wait for calibrated readings
before using them to make growing decisions.

[Documentation](../README.md) · [Monitor your garden](monitoring.md) · [Troubleshooting](troubleshooting.md)
