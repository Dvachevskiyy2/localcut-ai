import { defineConfig } from "@playwright/test";
import process from "node:process";

const python = process.platform === "win32" ? "..\\backend\\.venv\\Scripts\\python.exe" : "../backend/.venv/bin/python";
export default defineConfig({
  testDir: "./tests",
  workers: 1,
  timeout: 60_000,
  use: {
    baseURL: "http://127.0.0.1:8877",
    channel: process.env.PLAYWRIGHT_CHANNEL || undefined,
    viewport: { width: 1440, height: 1000 },
    screenshot: "only-on-failure",
    trace: "retain-on-failure",
  },
  webServer: {
    command: `"${python}" ../scripts/e2e_server.py`,
    url: "http://127.0.0.1:8877/api/health",
    reuseExistingServer: false,
    timeout: 30_000,
  },
});
