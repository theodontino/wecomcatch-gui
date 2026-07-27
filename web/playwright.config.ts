import { defineConfig, devices } from "@playwright/test";

// 单人 macOS 项目，最小必要覆盖：
//   - chromium：默认，CI 本地都用
//   - webkit：Safari 内核，macOS 真实用户；WCC 仅本机 macOS
//   - 不上 firefox：边际收益小
export default defineConfig({
  testDir: "./e2e",
  fullyParallel: false,
  workers: 1,
  retries: process.env.CI ? 1 : 0,
  timeout: 30_000,
  expect: { timeout: 5_000 },
  use: {
    baseURL: "http://127.0.0.1:4210",
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
  },
  webServer: {
    command: "npm run dev -- --port 4210",
    url: "http://127.0.0.1:4210",
    reuseExistingServer: !process.env.CI,
    timeout: 30_000,
  },
  projects: [
    { name: "chromium", use: { ...devices["Desktop Chrome"] } },
    { name: "webkit", use: { ...devices["Desktop Safari"] } },
  ],
});
