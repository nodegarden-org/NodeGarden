# NodeGarden Alpha identity

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../frontend/public/brand/nodegarden-logo-dark.svg">
  <img src="../frontend/public/brand/nodegarden-logo-light.svg" alt="NodeGarden" width="285">
</picture>

The Alpha logo pairs the two green leaves from the Hub and demo with
**NodeGarden** in Inter Variable 650. Keep the capital N and G, both ordinary
lowercase d characters and the original spacing. The leaves sit to the left
of the name. Use the same green for the leaves and **Garden**.

| Background | Node | Leaves and Garden |
| --- | --- | --- |
| Light | `#182431` | `#6BA46B` |
| Dark | `#E8EDF4` | `#83B77A` |

## Where to use each asset

- **Hub and demo.** Use [Brand](../frontend/src/design-system/layout/Brand.tsx)
  with live text. The default mark is 24 px square, followed by an 8 px gap and
  18 px type on a 26 px line. Below 360 px the dimensions are 16 / 8 / 15 / 22 px.
  When the demo controls need the space below 420 px, keep only the leaves visible
  and retain the accessible Home link.
- **Static pages and README.** Use the [light](../frontend/public/brand/nodegarden-logo-light.svg)
  or [dark](../frontend/public/brand/nodegarden-logo-dark.svg) outlined logo for
  the underlying surface. The self-contained first-boot page embeds the paths.
- **Browser tabs.** Use the [adaptive SVG](../frontend/public/favicon.svg) with
  transparent 16, 32 and 48 px PNG fallbacks. The ICO bundles the same sizes.
- **App and touch icons.** Use the [512 px tile](../frontend/public/brand/nodegarden-app-icon.png)
  and the [180 px touch icon](../frontend/public/apple-touch-icon.png).
- **GitHub organization.** Upload [nodegarden-avatar.png](github/nodegarden-avatar.png)
  manually to `nodegarden-org`. The 1024 × 1024 image uses `#83B77A` leaves on
  `#121820`. Keep the built-in padding for circular masks. Do not add text,
  a border or baked-in rounded corners.

See the [brand and trademark policy](../TRADEMARK.md) for use of the identity.

## Reproduce the assets

[identity.json](source/identity.json) is the Alpha 1 geometry, palette and Inter
650 glyph data. The [Inter license](source/Inter-OFL.txt) accompanies the outlines.
The export requires no network, browser, system fonts or product build.

From the repository root, point the exporter at a new or empty directory.
Node.js alone exports SVGs. The optional raster step uses Sharp 0.35.6, which
can be installed in a temporary directory outside the product dependencies.

```sh
tools=$(mktemp -d)
npm install --prefix "$tools" --no-save sharp@0.35.6
NODE_PATH="$tools/node_modules" node brand/source/export.cjs "$tools/NodeGarden-Alpha" --png
```

Compare the exported `svg/` and `icons/` files with their counterparts in
`frontend/public/brand/` and `frontend/public/`. The 512 px app export is named
`icons/app-icon-512.png` in the kit. The organization avatar is under `github/`.
Run `npm run test:brand` from `frontend/` and the first-boot tests after changes.

Supply the same export to the website. Its `npm run brand:icons` command
checks the approved file hashes. A new identity revision needs a reviewed
manifest update and a new icon cache version in both projects.
