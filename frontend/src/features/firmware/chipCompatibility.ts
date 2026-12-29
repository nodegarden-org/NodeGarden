/**
 * Does the board on the other end of the cable match the plan?
 *
 * The Web Serial loader reads CHIP_NAME during its connect handshake, and
 * until now nothing compared it to anything. An ESP32-S3 would accept an
 * ESP32 bootloader without complaint and become a board that does not boot,
 * cannot be recognised, and gives no clue why — after a full erase, so there
 * is no previous firmware to fall back to either.
 *
 * The check has to happen before the erase. Afterwards there is nothing left
 * to refuse on behalf of.
 */

/**
 * A description of the mismatch, or null when the two are compatible.
 *
 * An unreported chip name returns null rather than blocking: the hub's plan
 * is still required to get as far as writing, a quiet loader is not evidence
 * of the wrong board, and refusing every unnamed chip would lock out hardware
 * that works. What this prevents is the case we can actually prove — a chip
 * that named itself, and named a different family.
 */
export function chipFamilyMismatch(
  connectedChip: string | undefined | null,
  planChip: string | undefined | null,
): string | null {
  if (!connectedChip || !planChip) return null;

  const normalise = (value: string) => value.toLowerCase().replace(/[\s_-]/g, "");
  const connected = normalise(connectedChip);
  const expected = normalise(planChip);

  if (connected === expected) return null;

  if (connected.startsWith(expected)) {
    // esptool-js reports "ESP32-D0WD-V3" for a classic ESP32 and "ESP32-S3"
    // for a different family. Both start with "esp32", so the suffix decides:
    // a letter-plus-digit series marker (S3, C3, C6, H2, P4) is another
    // family, while a package/revision code is the same one.
    const suffix = connected.slice(expected.length);
    if (!/^[schp]\d/.test(suffix)) return null;
  }

  return `${connectedChip} (this board needs ${planChip})`;
}
