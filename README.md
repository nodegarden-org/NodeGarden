<p align="center">
  <img src="frontend/public/illustrations/768/system.water-culture.basil.webp" width="13%" alt="">
  <img src="frontend/public/illustrations/768/system.pot.chili.webp" width="17%" alt="">
  <img src="frontend/public/illustrations/768/garden.greenhouse.webp" width="24%" alt="">
  <img src="frontend/public/illustrations/768/system.grow-tower.strawberry.webp" width="18%" alt="">
  <img src="frontend/public/illustrations/768/system.nft-channel.lettuce.webp" width="13%" alt="">
</p>

<h1 align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="frontend/public/brand/nodegarden-logo-dark.svg">
    <img src="frontend/public/brand/nodegarden-logo-light.svg" width="285" alt="NodeGarden">
  </picture>
</h1>

<p align="center">
  <strong>Open NodeGarden. Know if your garden&nbsp;needs&nbsp;you.</strong><br>
  Self-hosted monitoring for hydroponics and gardens, from a single reservoir to a greenhouse.
</p>

<p align="center">
  <a href="#meet-nodegarden"><strong>Take the tour</strong></a> &nbsp; · &nbsp;
  <a href="docs/README.md">Docs</a> &nbsp; · &nbsp;
  <a href="CONTRIBUTING.md">Contribute</a>
</p>

## Meet NodeGarden

You check on your plants before work and again when you get home. Both times, everything looks fine. **What happened in between?**

NodeGarden is an open-source garden monitor you run at home. It brings sensor readings, camera images and your garden journal together in a browser. See what needs attention today and look back at what worked last season.

**Who is NodeGarden for?**

<details>
<summary><img src="frontend/public/illustrations/768/system.raised-bed.mixed.webp" width="34" align="middle" alt=""> <strong>Balcony &amp; backyard gardeners</strong></summary>

The soil looks dry on top. Is it time to water your tomatoes? Check the moisture near the roots and compare it with your watering notes to see how long a good soak lasts on a hot day.

[Read a sensor chart](docs/user-guide/monitoring.md#when-did-it-change)

</details>

<details>
<summary><img src="frontend/public/illustrations/768/system.nft-channel.lettuce.webp" width="34" align="middle" alt=""> <strong>Hydroponic growers</strong></summary>

Your pH looks fine this morning. Has it been creeping up all week? Plot pH alongside electrical conductivity (EC) and use your Journal to compare readings before and after a nutrient change.

[See notes and alerts in the Journal](docs/user-guide/monitoring.md#what-happened-before-the-change)

</details>

<details>
<summary><img src="frontend/public/illustrations/768/garden.greenhouse.webp" width="34" align="middle" alt=""> <strong>Greenhouse growers</strong></summary>

By breakfast, the greenhouse is warm again. Set a low temperature alert for your seedlings and check the overnight chart to see how cold it got and how long the chill lasted.

[See how alerts work](docs/user-guide/monitoring.md#what-set-off-the-alert)

</details>

<details>
<summary><img src="frontend/public/illustrations/768/garden.grow-rack.webp" width="34" align="middle" alt=""> <strong>Indoor growers</strong></summary>

Does your grow shelf heat up when the lights come on? Compare light and temperature at leaf height. If you move the lamp or add a fan, check the next day’s chart to see what helped.

[Compare two readings](docs/user-guide/monitoring.md#when-did-it-change)

</details>

<details>
<summary><img src="frontend/public/illustrations/768/board.esp32-devkit-30.webp" width="34" align="middle" alt=""> <strong>Makers &amp; first-time builders</strong></summary>

Turn your first ESP32 into a sensor you’ll use every day. Choose what you want to measure and NodeGarden shows you which parts you need and how to wire them, one connection at a time.

[See the guided setup](#start-small-grow-from-there)

</details>

<details>
<summary><img src="frontend/public/illustrations/768/board.esp32-cam.webp" width="34" align="middle" alt=""> <strong>Developers &amp; self-hosters</strong></summary>

Give a spare Linux laptop a second life as your garden Hub with [Host mode](SETUP.md#installing-on-a-machine-you-already-use). Want to check the greenhouse temperature while you make coffee? Use the HTTP API to put it on a kitchen display.

[HTTP API](docs/api_endpoints.md) · [System architecture](docs/development/architecture.md)

</details>

## Key features

<table>
  <tr>
    <td width="50%" align="center" valign="top">
      <a href="docs/user-guide/monitoring.md#does-anything-need-attention"><img src="docs/assets/readme/features/overview.webp" width="96" alt=""><br><strong>Garden overview</strong></a><br>
      See which reading triggered a warning.
    </td>
    <td width="50%" align="center" valign="top">
      <a href="docs/user-guide/monitoring.md#check-your-alert-rules"><img src="docs/assets/readme/features/alerts.webp" width="96" alt=""><br><strong>Custom alerts</strong></a><br>
      Set your own limits for pH, heat or moisture.
    </td>
  </tr>
  <tr>
    <td width="50%" align="center" valign="top">
      <a href="docs/user-guide/monitoring.md#when-did-it-change"><img src="docs/assets/readme/features/compare.webp" width="96" alt=""><br><strong>Compare readings</strong></a><br>
      Plot light and temperature on the same chart.
    </td>
    <td width="50%" align="center" valign="top">
      <a href="docs/user-guide/monitoring.md#what-happened-before-the-change"><img src="docs/assets/readme/features/journal.webp" width="96" alt=""><br><strong>Garden journal</strong></a><br>
      See watering notes alongside dry soil alerts.
    </td>
  </tr>
  <tr>
    <td width="50%" align="center" valign="top">
      <a href="docs/user-guide/hardware.md#follow-the-wiring-plan"><img src="docs/assets/readme/features/wiring.webp" width="96" alt=""><br><strong>Guided wiring</strong></a><br>
      Get a wiring plan for your board and sensor.
    </td>
    <td width="50%" align="center" valign="top">
      <a href="SETUP.md#installing-on-a-machine-you-already-use"><img src="docs/assets/readme/features/hub.webp" width="96" alt=""><br><strong>Self-hosting</strong></a><br>
      Run the Hub on a Linux laptop or Raspberry Pi.
    </td>
  </tr>
</table>

## Watch your garden grow

How long did it take to go from the first white flowers to ripe strawberries?

<table>
  <tr>
    <td align="center" width="33%" valign="top"><a href="docs/assets/readme/strawberry-may-04.webp"><img src="docs/assets/readme/strawberry-may-04.webp" width="100%" alt="a young strawberry plant in a terracotta pot on a balcony"></a><br>
      <strong>May 4</strong><br>Moved it outside.</td>
    <td align="center" width="33%" valign="top"><a href="docs/assets/readme/strawberry-may-21.webp"><img src="docs/assets/readme/strawberry-may-21.webp" width="100%" alt="two white blossoms at the front of the same strawberry plant"></a><br>
      <strong>May 21</strong><br>First flowers!</td>
    <td align="center" width="33%" valign="top"><a href="docs/assets/readme/strawberry-june-18.webp"><img src="docs/assets/readme/strawberry-june-18.webp" width="100%" alt="two ripe strawberries hanging over the rim of the pot"></a><br>
      <strong>June 18</strong><br>Picked two. Ate both.</td>
  </tr>
</table>

<p align="center"><em>AI-generated examples of a fixed ESP32-CAM view with sample Journal entries.</em></p>

**Four weeks from flower to fruit.** With an ESP32-CAM, you can check the live view, browse saved snapshots or turn those four weeks into a time-lapse. Keep notes in the Journal so next spring you’ll remember what worked.

## Start small. Grow from there.

Start with a single sensor for water temperature. Add pH and conductivity probes to a tower, or give the greenhouse its own camera.

<table>
  <tr>
    <td align="center" width="33%" valign="bottom"><img src="frontend/public/illustrations/768/system.water-culture.basil.webp" width="54%" alt="Basil growing in a small water reservoir"></td>
    <td align="center" width="33%" valign="bottom"><img src="frontend/public/illustrations/768/system.grow-tower.strawberry.webp" width="77%" alt="A vertical hydroponic tower with strawberries"></td>
    <td align="center" width="33%" valign="bottom"><img src="frontend/public/illustrations/768/garden.greenhouse.webp" width="96%" alt="Several crops growing together in a greenhouse"></td>
  </tr>
  <tr>
    <td align="center" width="33%" valign="top"><sub><strong>One reservoir</strong></sub></td>
    <td align="center" width="33%" valign="top"><sub><strong>A strawberry tower</strong></sub></td>
    <td align="center" width="33%" valign="top"><sub><strong>A greenhouse</strong></sub></td>
  </tr>
</table>

Choose what you want to measure. NodeGarden helps you identify the parts, guides you through wiring and shows you where to check your first reading.

<details>
<summary><strong>See the setup guide in action</strong></summary>

<p align="center">
  <a href="docs/assets/readme/setup-measurements.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/assets/readme/setup-measurements-dark.png"><img src="docs/assets/readme/setup-measurements.png" width="32%" align="top" alt="the measurement choices for a sensor node"></picture></a>
  <a href="docs/assets/readme/setup-parts.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/assets/readme/setup-parts-dark.png"><img src="docs/assets/readme/setup-parts.png" width="32%" align="top" alt="the example parts list for an ESP32 and an air sensor"></picture></a>
  <a href="docs/assets/readme/setup-wiring.png"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/assets/readme/setup-wiring-dark.png"><img src="docs/assets/readme/setup-wiring.png" width="32%" align="top" alt="a single connection in the wiring guide"></picture></a>
</p>

<p align="center"><em>Setup screens with example hardware. Follow the plan for your own board and sensor.</em></p>

[Connect your first node](docs/user-guide/hardware.md) · [Install or update firmware](docs/user-guide/firmware-updates.md)

</details>

## Your garden. Your data.

Small **ESP32 boards** send readings and images to your NodeGarden Hub. You choose where it runs.

- **Use what you have.** With [Host mode](SETUP.md#installing-on-a-machine-you-already-use), you can reuse an older 64-bit laptop, mini PC or home server running Debian or Ubuntu. Keep it awake and connected for continuous monitoring.
- **Give your garden its own computer.** A [dedicated Raspberry Pi 4](SETUP.md#raspberry-pi-4b) can sit beside your router and run the Hub around the clock.

Either way, your garden records live on your Hub. Open it from a phone or computer on your trusted local network, export readings as CSV or build on the HTTP API.

<details>
<summary><strong>Follow a reading from the sensor to the screen</strong></summary>

1. An **ESP32** measures the water temperature and publishes the reading over MQTT.
2. Mosquitto delivers it to the **FastAPI Hub**. The Hub checks the node, attempts to record the reading in InfluxDB and evaluates applicable alert rules. SQLite holds configuration, alerts and Journal entries.
3. The **React interface** listens for WebSocket events and can request fresh readings through the HTTP API.

[System architecture](docs/development/architecture.md) · [MQTT messages](docs/MQTT_CONTRACT.md) · [HTTP API](docs/api_endpoints.md) · [Local development](docs/dev/local-stack.md)

</details>

## Make it yours

> [!NOTE]
> **Open Alpha 4 is for supervised testing on a trusted local network.**
> Read the [current limitations](SECURITY.md#current-scope) before installing.
> Start with a [Raspberry Pi 4B](SETUP.md#raspberry-pi-4b) or an [existing Linux host](SETUP.md#installing-on-a-machine-you-already-use).
> Use the [signed release files](https://github.com/nodegarden-org/NodeGarden/releases/tag/v0.1.0-alpha.4) once the pre-release is public.

- [Explore the demo](docs/user-guide/getting-started.md#explore-without-connecting-a-node) — Choose **Explore NodeGarden** on a running Hub or visit `/explore` there. Try two read-only gardens without connecting a sensor.
- [Plan your first setup](docs/user-guide/hardware.md) — Check the hardware, [installation options](SETUP.md) and [first reading](docs/user-guide/getting-started.md#check-your-first-real-reading).
- [Build with us](CONTRIBUTING.md) — Improve a guide, contribute a fix or tell us what you discovered in your garden.

---

NodeGarden Core is licensed under [AGPL-3.0-only](LICENSE). Contributors keep their copyright and sign off under the [Developer Certificate of Origin](DCO). No contributor license agreement or copyright assignment is required. Plugin authors own their independent plugins and choose their licenses.

<p align="center">
  <a href="https://nodegarden.org">Project website</a> ·
  <a href="SUPPORT.md">Support</a> ·
  <a href="https://github.com/nodegarden-org/NodeGarden/issues">Issues</a> ·
  <a href="SECURITY.md">Security</a> ·
  <a href="docs/PLUGIN_POLICY.md">Plugin policy</a> ·
  <a href="TRADEMARK.md">Trademark policy</a> ·
  <a href="frontend/THIRD_PARTY_LICENSES.md">Third-party licenses</a>
</p>
