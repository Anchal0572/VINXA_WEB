import { defineConfig } from "@playwright/test";

export default defineConfig({
  testDir: "./tests",
  timeout: 30000,
  use: {
    baseURL: process.env.PLAYWRIGHT_BASE_URL || "http://localhost:3000",
    headless: true,
  },
  ...(process.env.CI || process.env.PW_START_SERVER
    ? {
        webServer: {
          command: process.env.CI
            ? "npm run start -- -p 3001"
            : "npx next dev -p 3001",
          url: "http://localhost:3001/dashboard",
          reuseExistingServer: !process.env.CI,
          timeout: 60000,
        },
      }
    : {}),
});
