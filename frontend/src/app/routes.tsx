import { createBrowserRouter } from "react-router-dom";
import { AppShell } from "./layout/AppShell";

// The guided workspaces share the production Hardware shell.
import DashboardPage from "../features/dashboard/DashboardPage";
import GardenDetailPage from "../features/gardens/GardenDetailPage";
import NodeInventoryPage from "../features/nodes/NodeInventoryPage";
import NodeDetailPage from "../features/nodes/NodeDetailPage";
import { HardwareEdit } from "../features/nodes/HardwareEdit";
import { LivingInterpretation } from "../features/nodes/interpretation/LivingInterpretation";
import FirmwarePage from "../features/firmware/FirmwarePage";
import OnboardingPage from "../features/onboarding/OnboardingPage";
import OnboardingWizard from "../features/onboarding/OnboardingWizard";
import SettingsPage from "../features/settings/SettingsPage";
import NotFoundPage from "../components/NotFoundPage";
import JournalPage from "../features/journal/JournalPage";

export const router = createBrowserRouter([
  {
    path: "/",
    element: <AppShell />,
    children: [
      { index: true, element: <DashboardPage /> },
      { path: "gardens/:gardenId", element: <GardenDetailPage /> },
      { path: "gardens/:gardenId/systems/:systemId", element: <GardenDetailPage /> },
      { path: "nodes", element: <NodeInventoryPage /> },
      { path: "nodes/:nodeId", element: <NodeDetailPage /> },
      { path: "nodes/:nodeId/:tabId", element: <NodeDetailPage /> },
      { path: "nodes/:nodeId/config/hardware", element: <HardwareEdit /> },
      { path: "nodes/:nodeId/config/wiring", element: <HardwareEdit /> },
      { path: "nodes/:nodeId/config/interpret/:deviceId", element: <LivingInterpretation /> },
      // No `alerts` route. Alert attention is spatial (Overview → Garden →
      // Node) and Alert history is temporal (Journal); the legacy global list
      // page was removed once both projections owned its responsibilities.
      { path: "journal", element: <JournalPage /> },
      { path: "firmware", element: <FirmwarePage /> },
      { path: "firmware/upload", element: <FirmwarePage /> },
      { path: "firmware/review", element: <FirmwarePage /> },
      { path: "firmware/update", element: <FirmwarePage /> },
      { path: "firmware/node/:nodeId", element: <FirmwarePage /> },
      { path: "firmware/usb", element: <FirmwarePage /> },
      { path: "/onboarding", element: <OnboardingPage /> },
      { path: "/onboarding/:nodeId", element: <OnboardingWizard /> },
      { path: "settings/*", element: <SettingsPage /> },
      { path: "*", element: <NotFoundPage /> },
    ],
  },
]);
