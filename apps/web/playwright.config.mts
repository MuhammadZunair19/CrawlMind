import { randomBytes } from "node:crypto";
import { fileURLToPath } from "node:url";
import { defineConfig } from "@playwright/test";

const root = fileURLToPath(new URL("../../", import.meta.url));
const webPort = process.env.CRAWLMIND_WEB_PORT || "3030";
const fixturePort = process.env.CRAWLMIND_E2E_FIXTURE_PORT || "8830";
const origin = `http://127.0.0.1:${webPort}`;
const api = `http://127.0.0.1:${fixturePort}`;
const python = process.env.CRAWLMIND_PYTHON || (process.platform === "win32" ? ".venv/Scripts/python.exe" : "python");

process.env.CRAWLMIND_E2E_ADMIN_EMAIL ??= `playwright-admin-${randomBytes(6).toString("hex")}@example.com`;
process.env.CRAWLMIND_E2E_ADMIN_PASSWORD ??= randomBytes(32).toString("hex");

export default defineConfig({
  testDir: "./tests/e2e",
  timeout: 180_000,
  expect: { timeout: 12_000 },
  workers: 1,
  retries: 0,
  use: { baseURL: origin, browserName: "chromium", colorScheme: "light", actionTimeout: 12_000, viewport: { width: 1440, height: 1000 } },
  webServer: process.env.CRAWLMIND_E2E_COMPOSE === "1" ? undefined : [
    {
      command: `"${python}" tests/e2e/server.py --port ${fixturePort} --origin ${origin}`,
      cwd: root,
      url: `${api}/api/v1/health/ready`,
      timeout: 60_000,
      reuseExistingServer: false,
    },
    {
      command: `npm run start -- --port ${webPort}`,
      url: `${origin}/api/health`,
      env: { CRAWLMIND_INTERNAL_API_URL: api, NEXT_TELEMETRY_DISABLED: "1" },
      timeout: 60_000,
      reuseExistingServer: false,
    },
  ],
});
