/*
  Entry point of the P2 connected Daily Experience (Design System v2).
  Standalone Vite page beside the P1 gallery: not wired into the app
  router, not part of the production build, no legacy global stylesheet.

  Run:  npm run reference:daily   →   http://localhost:5174/daily.html
*/
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { DailyApp } from "./DailyApp";

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <DailyApp />
  </StrictMode>,
);
