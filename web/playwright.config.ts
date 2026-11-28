import { defineConfig, devices } from '@playwright/test'

const PORT = 3101
const BASE_URL = `http://localhost:${PORT}`

export default defineConfig({
  testDir: `e2e`,
  forbidOnly: Boolean(process.env.CI),
  retries: process.env.CI ? 1 : 0,
  use: {
    ...devices[`Pixel 7`],
    baseURL: BASE_URL,
    trace: `retain-on-failure`,
  },
  webServer: {
    command: `uv run python e2e/serve.py ${PORT}`,
    gracefulShutdown: { signal: `SIGTERM`, timeout: 5000 },
    url: BASE_URL,
  },
})
