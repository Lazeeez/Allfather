import { defineConfig, devices } from "@playwright/test";

// Allow the repository search and vector search suites to run side by side.
const port = Number(process.env.ALLFATHER_E2E_PORT ?? 4173);
if (!Number.isInteger(port) || port < 1 || port > 65535) throw new Error("Invalid ALLFATHER_E2E_PORT");

// End-to-end tests of the production build (npm run build first). GitHub is replaced by a
// fixture repository (e2e/fixture.ts), so runs are deterministic and never rate-limited.
export default defineConfig({
  testDir: "e2e",
  testMatch: /.*\.e2e\.ts$/,
  timeout: 60_000,
  retries: process.env.CI ? 1 : 0,
  reporter: process.env.CI ? "github" : "list",
  use: { baseURL: `http://localhost:${port}/`, serviceWorkers: "block", trace: "retain-on-failure" },
  projects: [
    { name: "desktop", use: { ...devices["Desktop Chrome"] }, testIgnore: /mobile\.e2e\.ts$/ },
    { name: "phone", use: { ...devices["Pixel 7"] }, testMatch: /mobile\.e2e\.ts$/ },
    { name: "firefox", use: { ...devices["Desktop Firefox"] }, testIgnore: /mobile\.e2e\.ts$/ },
    { name: "webkit", use: { ...devices["Desktop Safari"] }, testIgnore: /mobile\.e2e\.ts$/ },
    { name: "iphone", use: { ...devices["iPhone 14"] }, testMatch: /mobile\.e2e\.ts$/ },
  ],
  webServer: {
    command: process.env.WITH_HEADERS ? `node scripts/serve-dist.mjs ${port}` : `npm run preview -- --port ${port} --strictPort`,
    port,
    reuseExistingServer: !process.env.CI,
  },
});
