/**
 * REFERENCE-ONLY, ILLUSTRATIVE release highlights (P4.2-OE1).
 *
 * The hub stores one optional free-text `changelog` per artifact, given at
 * upload (ota/api.py `upload_firmware`); it has no structured highlights.
 * The approved "What's new" shows a few key points above the full notes,
 * so this fixture stands in for that structured field, keyed by the exact
 * SHA-256 the hub test recorded. Nothing here is derived from a version,
 * a build identity or the binary, and the page marks it as illustrative.
 * A6 requirement: structured release highlights in the artifact metadata.
 */
export const RELEASE_HIGHLIGHTS: Readonly<Record<string, readonly string[]>> = {
  // 0.2.3 (b7e41c2a): the hub's own artifact.
  "23a3399f8a0c39d0cfa2f596a8a14bf3f22a52e9c5cb37cbf0babfe10fbacdc8": [
    "Steadier Wi-Fi after a router restart",
    "Quicker soil moisture readings",
  ],
  // 0.2.2 (4a7d19e3): an older upload.
  "6ed407e6522759d2e2f58e694c29f60e25254716aafc7ad3a4cfddb8d2d31765": [
    "SHT45 air sensor support",
  ],
  // 0.2.4 (c51d8e07): the compatible upload the reference offers.
  "9c006e74a6f9b63eb9517a8c8c2f1d7d49867b17f0c75c8cb1735e7f345e0b08": [
    "Longer battery life while sleeping",
  ],
};
