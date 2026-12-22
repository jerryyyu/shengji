import { defineConfig } from "vitest/config";

export default defineConfig({
  test: {
    environment: "jsdom",     // localStorage + a DOM for component tests later
    include: ["src/**/*.test.ts", "src/**/*.test.tsx"],
    setupFiles: ["src/testSetup.ts"],
    env: { VITE_BOARD_STAND_IN: "1" },   // one paid board drawn with stand-in art (src/boards/registry.ts)
  },
});
