import { defineConfig } from '@playwright/test'

const baseURL = 'http://127.0.0.1:8765'
const python = process.platform === 'win32' ? '.venv\\Scripts\\python.exe' : '.venv/bin/python'
export default defineConfig({
  testDir: 'tests', workers: 1, reporter: 'list',
  use: { baseURL, channel: process.env.BROWSER_CHANNEL || 'msedge', viewport: {width:1440,height:900} },
  webServer: {
    command: 'cd .. && ' + python + ' -m uvicorn backend.api:app --host 127.0.0.1 --port 8765',
    url: baseURL, reuseExistingServer: true,
  },
})
