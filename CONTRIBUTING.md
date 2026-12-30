# Contributing to NodeGarden

Thanks for wanting to work on NodeGarden. This document covers the licensing
and ownership ground rules, plus the practical basics for sending a change.

- Project website: <https://nodegarden.org>
- Source and issue tracker: <https://github.com/nodegarden-org/NodeGarden>

## Where to start

For help, feedback or a bug report, start with [Support](SUPPORT.md).

- Trace a reading through the [system architecture](docs/development/architecture.md).
- [Run a focused test](docs/dev/local-stack.md#start-with-a-focused-test)
  or set up an [isolated local stack](docs/dev/local-stack.md).
- For component work, see [frontend development](frontend/README.md)
  and [node firmware](firmware/README.md).
- Before sharing diagnostics or reporting a security concern, read the
  [security policy](SECURITY.md).

## Project principles

- The NodeGarden Core stays free and open source.
- Contributors keep the copyright in their own contributions.
- There is no copyright assignment.

## Core license

NodeGarden Core is licensed under **AGPL-3.0-only** — GNU Affero General Public
License version 3, that version only, not "or any later version". The full text
is in [LICENSE](LICENSE).

Contributions to the Core are submitted under AGPL-3.0-only. If you modify a
third-party component that carries its own license, that component's license
continues to apply to it.

## Developer Certificate of Origin

NodeGarden uses the Developer Certificate of Origin 1.1 ([DCO](DCO)). Every
commit in a pull request needs a sign-off:

```bash
git commit -s
```

That adds a trailer to the commit message:

```text
Signed-off-by: Your Name <you@example.com>
```

Use a stable identity and an address you can be reached at. That identity can
be your legal name or a consistent public or pseudonymous one — the project does
not require you to disclose a legal name. What matters is that you use the same
identity across your contributions and that the address reaches you. You remain
personally responsible for the certification you make under that identity.

Signing off means you certify the statements in the [DCO](DCO): that you wrote
the contribution, or that you have the right to submit work you did not write
under this project's license. It is a statement about the *provenance* of your
contribution — it does not transfer your copyright to anyone.

If you forget, `git commit --amend -s` fixes the last commit, and
`git rebase --signoff` fixes a branch.

CI checks every commit in a pull request for the trailer
(`scripts/ci/check-dco.sh`, which you can also run locally). It checks that a
sign-off is present and well formed — it does not verify who you are, because
a text trailer cannot. The sign-off is your assertion, and it is worth exactly
what an assertion is worth. The check deliberately does not require the
sign-off to match the commit author: the DCO's own clause (b) exists so you
can pass on somebody else's patch.

## No CLA

NodeGarden does not require a Contributor License Agreement or any copyright
assignment. Current project governance is: **DCO, no CLA.** You keep your
copyright; NodeGarden receives your contribution under AGPL-3.0-only like
everyone else.

## Pull request basics

Keep it lightweight:

- One focused change per pull request.
- Add or update tests where the change is testable.
- Update the docs when behavior changes — the contracts under `docs/` are
  treated as authoritative and should not drift from the code.
- Say what the user-facing impact is, including "none" when it is a refactor.
- Every commit signed off (see above).

## AI-assisted contributions

AI-assisted development is permitted. There is no anti-AI policy here.

You remain responsible for everything you submit, whether or not a tool helped
you write it. That means you are responsible for the provenance of the code,
for third-party rights, for license compatibility, and for the correctness of
the contribution. Using an AI coding assistant does not change or weaken your
DCO sign-off.

## Plugins

An independent NodeGarden plugin is **not** automatically a contribution to the
NodeGarden Core.

Plugin authors keep their copyright, choose their own plugin license, and may
maintain and distribute their plugin however they like. Being compatible with
NodeGarden does not transfer any ownership to the project, and neither would
being listed in a future official plugin catalog.

See [docs/PLUGIN_POLICY.md](docs/PLUGIN_POLICY.md).

## Community content

Community-generated content — plant profiles, nutrient recipes, grow and garden
templates, documentation, tutorials, illustrations, presets, datasets — belongs
to whoever created it. Submitting content to NodeGarden does not by itself hand
its ownership to the project.

A future community-content platform may require a clearly stated non-exclusive
publishing license. If it does, the terms will be disclosed before you submit,
not after.

## Trademark

Contributing code does not grant any right to use the NodeGarden name or brand
to present something as an official NodeGarden product. Truthful compatibility
statements are welcome; impersonating the official project is not.

See [TRADEMARK.md](TRADEMARK.md).
