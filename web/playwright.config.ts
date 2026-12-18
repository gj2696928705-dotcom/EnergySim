import { defineConfig } from '@playwright/test'

const port = Number(process.env.ENERGYSIM_PORT || 8765)
if (!Number.isInteger(port) || port < 1 || port > 65535) throw Error('Invalid ENERGYSIM_PORT')
const baseURL = 'http://127.0.0.1:' + port
const python = process.platform === 'win32' ? '.venv\\Scripts\\python.exe' : '.venv/bin/python'
export default defineConfig({
  testDir: 'tests', workers: 1, reporter: 'list',
  use: { baseURL, channel: process.env.BROWSER_CHANNEL || 'msedge', viewport: {width:1440,height:900} },
  webServer: {
    command: 'cd .. && ' + python + ' -m uvicorn backend.api:app --host 127.0.0.1 --port ' + port,
    url: baseURL, reuseExistingServer: true,
  },
})
