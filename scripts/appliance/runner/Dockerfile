# The NodeGarden Appliance image builder's execution environment.
#
# The builder needs root and a pile of block-device tooling. Rather than ask
# a developer to give a build script their laptop's disks — and rather than
# require losetup, sfdisk, resize2fs and qemu-user-static to be installed on
# every machine that builds an image — the builder runs itself inside this
# container.
#
# It is NOT part of the appliance. Nothing here ends up in the produced
# image; this is the workshop, not the product.
#
# Pinned by digest: the tag debian:trixie-slim moves, and a builder whose own
# toolchain changes underneath it cannot explain its own output.
FROM debian:trixie-slim@sha256:d7e12182ce18b85b93007c1dedf31f2d29e01ccf3182cc4017c709b6259bc132

# Each line earns its place:
#   ca-certificates, curl  fetch the pinned upstream image and Docker's apt key
#   xz-utils               decompress upstream, compress the artifact
#   util-linux             losetup, mount, findmnt, lsblk, blkid
#   fdisk                  sfdisk, to extend the working root partition
#   e2fsprogs              e2fsck, resize2fs
#   dosfstools             fsck.vfat, to check the Pi boot filesystem
#   qemu-user-static       ARM64 fallback for binfmt handlers without flag F
#   python3-minimal        reads the OCI index inside a container archive
#
# On that last one: a `docker save` archive names its platform, its manifest
# digest and its config digest in JSON, and both the payload verifier and the
# image qualifier run inside THIS container. Parsing JSON with sed would be a
# worse answer than installing a JSON parser into a build-only image.
#
# It is a WORKSHOP dependency and it never reaches the appliance. The payload
# manifest the Appliance itself reads on first boot is deliberately flat
# KEY=VALUE for exactly that reason — D3.4 needs no parser at all.
RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      bash ca-certificates curl xz-utils util-linux fdisk e2fsprogs \
      dosfstools coreutils findutils sed gawk qemu-user-static \
      python3-minimal \
 && rm -rf /var/lib/apt/lists/*

ENTRYPOINT ["/bin/bash"]
