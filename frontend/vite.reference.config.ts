import { fileURLToPath } from "node:url";
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// Design System v2 reference: the P1 component gallery (index.html) and the
// P2 connected Daily Experience (daily.html). Separate from vite.config.ts
// so the production build, its entry and its output stay untouched.
export default defineConfig({
  root: fileURLToPath(new URL("./reference", import.meta.url)),
  base: "./",
  define: { __ATTENTION_RULE_FIXTURES__: true, "import.meta.env.ATTENTION_RULE_FIXTURES": true },
  plugins: [react(), {
    // P4.6 only. Reuse RuleScopeDialog and useAlerts. Its topology,
    // channel subscription and API transport must stay inside the fixture.
    name: "reference-rule-port",
    enforce: "pre",
    resolveId(source, importer) {
      const dialog = importer?.endsWith("/src/features/alerts/RuleScopeDialog.tsx");
      const alerts = importer?.endsWith("/src/hooks/useAlerts.ts");
      if ((dialog && ["../../hooks/useNodes", "../../hooks/useGardens", "../../providers/useWebSocket"].includes(source))
          || (alerts && source === "../api/alerts")) {
        return fileURLToPath(new URL("./reference/manage/rulePort.ts", import.meta.url));
      }
    },
  }],
  server: { port: 5174, strictPort: false },
  preview: { port: 4174 },
  build: {
    outDir: "dist",
    emptyOutDir: true,
    rollupOptions: {
      input: {
        gallery: fileURLToPath(new URL("./reference/index.html", import.meta.url)),
        daily: fileURLToPath(new URL("./reference/daily.html", import.meta.url)),
      },
    },
  },
});
