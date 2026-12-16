import { defineConfig } from "vite";

export default defineConfig({
  build: {
    lib: {
      entry: "src/panel.ts",
      formats: ["es"],
      fileName: () => "panel.js",
    },
    outDir: "../custom_components/sonoff_device_hub/frontend",
    emptyOutDir: true,
    sourcemap: false,
    license: { fileName: "THIRD_PARTY_LICENSES.md" },
  },
});
