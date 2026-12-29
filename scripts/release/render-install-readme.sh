#!/usr/bin/env bash
#
# render-install-readme.sh — the install guide that ships inside the bundle.
#
#   render-install-readme.sh <version> > README-INSTALL.md
#
# Deliberately short. It is read by somebody who downloaded a tarball and
# wants a working NodeGarden, not by somebody studying the project. Anything
# that is not on the path from "downloaded" to "the UI is open" belongs in
# docs/, not here.
#
# Generated rather than tracked so the version in the text cannot drift from
# the version in the archive name.

set -euo pipefail

VERSION="${1:?usage: render-install-readme.sh <version>}"

cat <<EOF
# NodeGarden ${VERSION} — Install

NodeGarden is a self-hosted garden monitoring platform. This bundle installs
it onto a Linux machine you already have.

- Website: <https://nodegarden.org>
- License: AGPL-3.0-only (see \`LICENSE\`)

This is a **Closed Alpha** release. Expect rough edges, and do not run it as
your only record of anything you care about.

## Requirements

**Qualified:** Debian 12 (Bookworm), 64-bit — \`amd64\` or \`arm64\`.

**Unqualified / best effort:** Ubuntu and other Debian-family systems.
NodeGarden will probably install and run, but this release has not been
clean-room tested on them. Please report what you find.

You also need:

- **Docker** with Compose v2. If Docker is absent, the installer offers to
  install it (\`--install-docker\`) and never does so behind your back.
- **Network access** — the release images are downloaded during installation.
- **About 3 GB of free disk space** for images and the initial data layout.
- **Root**, via \`sudo\`.

You do **not** need Git, Node.js, Python, PlatformIO or a copy of the
NodeGarden source. You do not need to know whether your machine is Intel or
ARM: Docker selects the right image automatically.

## Install

\`\`\`bash
tar -xzf nodegarden-${VERSION}.tar.gz
cd nodegarden-${VERSION}
sudo ./install.sh
\`\`\`

The installer checks the machine before it changes anything, then shows you
exactly what it will do and waits for you to agree.

By default it treats your machine as somebody else's: it does not rename the
host, touch the firewall, or replace the system time service. It confines
itself to \`/opt/nodegarden\` and Docker containers.

When it finishes, **open the URL it prints.**

## If a port is already in use

The installer stops in preflight, before it has changed anything, and tells
you which port is taken. It never picks a different port behind your back,
because the address it hands you would then be wrong. Re-run with ports that
are free:

\`\`\`bash
sudo HTTP_PORT=8088 MQTT_PORT=1884 ./install.sh
\`\`\`

Nodes are provisioned with whichever MQTT port you chose, so nothing else
needs adjusting.

## Diagnostics

\`\`\`bash
sudo /opt/nodegarden/nodegarden-report
\`\`\`

Writes a single support artifact describing the installation. It collects
only what it names, and never MQTT or WiFi credentials, tokens, or your
database.

## Re-running and removing

Re-running \`install.sh\` is safe: everything under \`/opt/nodegarden/data\`
is preserved.

\`/opt/nodegarden/.uninstall-state\` records the host-level changes
NodeGarden actually made, so they can be reversed.

## Options

\`\`\`
--mode=host          (default) install as a guest on an existing machine
--mode=appliance     install onto a machine NodeGarden owns
--yes                approve the printed plan without prompting
--with-usb-flashing  allow flashing ESP32 nodes over USB from this machine
--with-ntp-server    let NodeGarden serve time to nodes (changes a host service)
--install-docker     permit installing Docker when it is absent
--with-docker-group  add your user to the 'docker' group (root-equivalent)
\`\`\`

Run \`./install.sh --help\` for the complete list.

Ports, the install directory and the address nodes dial are environment
variables rather than flags, because they are also what a re-run must keep
stable:

\`\`\`
HTTP_PORT       host port for the web UI (default 80)
MQTT_PORT       host port for the MQTT broker (default 1883)
NODEGARDEN_BASE install directory (default /opt/nodegarden)
HUB_ADDRESS     address ESP32 nodes dial; detected when not set
\`\`\`
EOF
