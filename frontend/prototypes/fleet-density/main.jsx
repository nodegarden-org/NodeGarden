/*
  Entry point for the local prototype gallery. Standalone Vite page — it is
  not wired into the app router and never touches the production
  NodeInventoryPage.

  Run:  npm run dev   →   http://localhost:5173/prototypes/fleet-density/
*/

import { StrictMode } from "react";
import { createRoot } from "react-dom/client";

// The real NodeGarden design tokens and base styles, so the prototypes are
// reviewed in the app's actual visual language.
import "../../src/styles/tokens.css";
import "../../src/index.css";

import { BareVariant, PrototypeGallery } from "./PrototypeGallery.jsx";

const params = new URLSearchParams(window.location.search);
const bare = params.get("frame") === "bare";

createRoot(document.getElementById("root")).render(
  <StrictMode>
    {bare ? (
      <BareVariant
        variant={params.get("variant") ?? "A"}
        theme={params.get("theme") === "dark" ? "dark" : "light"}
        structuredProps={{
          showColumnHeadings: params.get("headings") === "1",
          fleet: params.get("fleet") === "calm" ? "calm" : "stress",
          showSetup: params.get("setup") !== "0",
        }}
      />
    ) : (
      <PrototypeGallery />
    )}
  </StrictMode>,
);
