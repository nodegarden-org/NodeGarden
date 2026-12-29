/** One module graph for test-ds-v2-manage.mjs (the P3 fixture hub is a singleton shared by the manage modules). */
export * as ds from "../src/design-system/index";
export { hub as p3 } from "../reference/first/hub";
export { manageHub } from "../reference/manage/hub";
export * as fleet from "../reference/manage/model/fleet";
export * as workshop from "../reference/manage/model/workshop";
export * as world from "../reference/manage/model/world";
export * as seeds from "../reference/manage/fixtures/seeds";
export * as installWorld from "../reference/first/fixtures/installWorld";
export * as router from "../reference/daily/router";
export * as screens from "../reference/manage/screens/Workshop";
export { resetWorkshopMemory, remember } from "../reference/manage/screens/memory";
export * as preferences from "../reference/manage/preferences";
export { DOCK_LABEL_FADE_MS, DOCK_LABEL_SHOW_MS } from "../src/design-system/layout/AppShell";
// P4.2 Firmware & OTA
export { otaHub, libraryNow, firmwareFacts, statusNow } from "../reference/manage/otaHub";
export * as libraryModel from "../reference/manage/model/library";
export * as otaModel from "../reference/manage/model/otaHub";
export * as fwModel from "../reference/manage/model/firmware";
export * as otaLiving from "../reference/manage/model/otaLiving";
export * as otaScenarios from "../reference/manage/fixtures/otaScenarios";
export * as firmwareScreens from "../reference/manage/screens/Firmware";
export { resetFirmwareMemory, fwMemory } from "../reference/manage/screens/firmwareMemory";
export * as otaFlow from "../src/features/firmware/otaRequestFlow";
export * as otaPresent from "../src/features/firmware/otaPresentation";
export * as stage from "../reference/shared/OperationStage";
// P4.3a
export { configurationHub } from "../reference/manage/configurationHub";
export * as configModel from "../reference/manage/model/configuration";
// P4.3b exercises the same graph as the shared P3 screens.
export { hardwareRefusal } from "../reference/manage/configurationHub";
export { withHardware } from "../reference/manage/fixtures/hardware";
export { StoredWiring } from "../reference/first/screens/Wiring";
export { newRequestKey } from "../reference/first/session";
export * as edit from "../reference/first/model/edit";
export * as guard from "../reference/first/model/guard";
export * as resolve from "../reference/first/model/resolve";
export * as wiring from "../reference/first/model/wiring";
export * as submission from "../reference/first/model/submission";
export { applyView } from "../reference/first/model/apply";
export * as cal from "../reference/manage/interpretation/hub";
export * as calModel from "../reference/manage/interpretation/model";
export * as calFixtures from "../reference/manage/interpretation/fixtures";
export * as ranges from "../reference/manage/interpretation/range";
export * as technical from "../reference/manage/lifecycle";
