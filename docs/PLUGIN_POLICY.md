# NodeGarden Plugin Ecosystem Policy

> Policy document. No plugin system, Plugin SDK or plugin catalog exists in this
> repository yet — this records the intended model before any of it is built.

## Principle

NodeGarden wants an open extension ecosystem, similar in spirit to OctoPrint's.

An independent NodeGarden plugin is not a contribution to the NodeGarden Core,
and the Core's AGPL-3.0-only license is not a claim of ownership over plugins
that other people write.

## Ownership

The plugin author owns the plugin.

Writing a plugin that works with NodeGarden transfers nothing to the NodeGarden
project. Neither does being listed later in an official NodeGarden catalog.

## Licensing

The plugin author chooses the plugin's license.

A future official catalog is expected to contain plugins under a range of terms
— MIT, Apache-2.0, GPL, AGPL, other open-source licenses, and commercial or
proprietary terms. Plugins are not required to be AGPL merely because the Core
is AGPL.

Note that licensing outcomes can depend on how a plugin is technically
integrated and on applicable law. This policy states the project's intent for
the ecosystem; it is not a legal opinion that every conceivable integration
produces an independent work.

## Commercial plugins

Allowed in principle. A plugin may be paid, may require a subscription, and may
be part of a commercial product.

## Cloud-connected plugins

Allowed in principle, with transparency.

A plugin that talks to an external service is not disfavored — but users must be
able to see what they are agreeing to before they install it. NodeGarden's
philosophy is that users control their own tradeoffs, which requires that the
tradeoff be visible.

## Future official plugin catalog

The future official catalog is intended to be a curated **index**, not an
ownership mechanism.

Listing a plugin does **not**:

- transfer copyright or any ownership to NodeGarden
- make NodeGarden the maintainer of the plugin
- imply endorsement, security certification or warranty

The catalog may curate, reject, flag, delist or mark plugins as incompatible
according to published catalog rules.

## Required transparency for future listings

A catalog entry is expected to disclose at minimum:

- plugin name
- author / maintainer
- version
- compatible NodeGarden versions
- plugin license or commercial terms
- project / homepage URL
- support or contact information, where appropriate

And, where applicable, to disclose transparently:

- commercial functionality and paid features
- required external accounts
- required cloud services
- outbound network access
- telemetry
- data leaving the local NodeGarden system
- a privacy policy, where user data is transmitted externally

The purpose is transparency, not banning commercial or cloud-connected plugins.

## Official vs community vs listed

These three terms mean different things and should not be used
interchangeably:

| Term | Meaning |
|------|---------|
| **Official NodeGarden plugin** | Maintained and published by the official NodeGarden project. |
| **Community plugin** | An independent third-party extension. |
| **Listed plugin** | Present in a future official NodeGarden catalog. |

**Listed does not mean official.** A listed plugin is an independently owned
plugin that appears in the index. This distinction is expected to be visible in
the plugin UI and catalog when they are built.

Naming follows from this, and from [TRADEMARK.md](../TRADEMARK.md): a community
plugin may say "a plugin for NodeGarden" or "compatible with NodeGarden", while
names that present it as project-maintained — `NodeGarden SoilWizard`,
`Official NodeGarden Soil Plugin` — are for plugins the project actually
maintains.

## Technical boundary

The future Plugin API / SDK should be designed so that independent plugins can
remain meaningfully separate extensions, with clear technical boundaries between
plugin code and the Core.

This is a design goal for the API, stated as project intent. It is not a promise
about the legal result of every possible integration mechanism.

## Future SDK

**NOT YET IMPLEMENTED / NOT YET LICENSED.**

A future NodeGarden Plugin SDK is expected to use a permissive license, likely
Apache-2.0, so that plugin authors are free to choose their own licensing model
for their plugins.

No SDK code and no SDK license file exists yet, and none is being added
speculatively.
