import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import App from "./app/App";
import { exploring } from "./app/entry";
import { createThemeStore } from "./hooks/themeStore";
import { ThemeContext } from "./hooks/useTheme";
import "./styles/tokens.css";
import "./index.css";

// Set the root and browser chrome before the first route renders.
const theme = createThemeStore(window, exploring);
if (import.meta.hot) import.meta.hot.dispose(theme.dispose);

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <ThemeContext.Provider value={theme}>
      <App />
    </ThemeContext.Provider>
  </StrictMode>
);
