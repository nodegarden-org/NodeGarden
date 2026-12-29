/*
  Entry point of the P1 reference gallery (Design System v2).
  Standalone Vite page: not wired into the app router, not part of the
  production build, and not importing the legacy global stylesheet.

  Run:  npm run reference   →   http://localhost:5174/
*/
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { Gallery } from "./Gallery";

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <Gallery />
  </StrictMode>,
);
