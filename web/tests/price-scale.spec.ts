import { test, expect } from '@playwright/test'
import { readFile } from 'node:fs/promises'
import type { Run } from '../src/model'

const factors = [1, 1e-6, 1e-8, 5e-9, 1e-9, 0, 'flat-0.003'] as const

function close(actual:number, expected:number) {
  expect(Math.abs(actual - expected)).toBeLessThanOrEqual(Math.abs(expected) * 1e-12)
}

for (const factor of factors) {
  test('导入电价、页面、接口与下载一致 '+factor, async ({page})=>{
    await page.goto('/')
    await expect(page.locator('.bill strong')).toHaveText('132.56')
    const scene = await (await page.request.get('/api/example')).json()
    const flat = factor === 'flat-0.003'
    scene.price = scene.price.map((v:number)=>flat ? 0.003 : v*factor)
    await page.locator('input[type=file]').setInputFiles({
      name:'prices.json',mimeType:'application/json',buffer:Buffer.from(JSON.stringify(scene))
    })
    await expect(page.locator('.title span')).toHaveText('导入场景')
    const response = page.waitForResponse(r=>r.url().endsWith('/api/compare'))
    await page.getByRole('button',{name:'对比策略'}).click()
    const run:Run = await (await response).json()
    await expect(page.getByRole('button',{name:'对比策略'})).toBeEnabled()
    expect(run.scenario).toEqual(scene)
    const costs = flat ? [0.75,0.7014,0.5814] : [184,164.56,132.56].map(x=>x*factor)
    const keys = ['A','B','C'] as const
    const rates = costs.map(c=>costs[0] ? (costs[0]-c)/costs[0] : null)
    for(const [i,key] of keys.entries()){
      const result = run.results[key]
      expect(result.status).toBe(i===0?'rule':'optimal')
      close(result.metrics!.cost,costs[i])
      if(rates[i]===null) expect(result.savings_rate).toBeNull()
      else close(result.savings_rate!,rates[i]!)
      const displayed=await page.locator('.costs button b').nth(i).innerText()
      const visible=Number(displayed.split(' ')[0])
      if(flat) expect(visible).toBe(Number(costs[i].toFixed(2)))
      else close(visible,costs[i])
    }
    if(factor===0) await expect(page.locator('.saving')).not.toContainText('%')
    else if(!flat) await expect(page.locator('.saving')).toContainText('27.96%')
    const headline=await page.locator('.bill strong').innerText()
    close(Number(headline),flat ? 0.58 : costs[2])
    await page.getByRole('button',{name:'导出结果'}).click()
    async function download(name:string){
      const pending = page.waitForEvent('download')
      await page.getByRole('button',{name}).click()
      return readFile(await (await pending).path(),'utf8')
    }
    const json=JSON.parse(await download('完整结果 JSON'))
    expect(json).toEqual(run)
    const rows=(await download('策略汇总 CSV')).split(/\r?\n/).slice(1)
    expect(rows).toHaveLength(3)
    for(const [i,row] of rows.entries()){
      const fields=row.split(',')
      close(Number(fields[3]),costs[i])
      close(Number(fields[10]),costs[0]-costs[i])
      expect(fields[11]).toBe(rates[i]===null ? '""' : '"'+Number((rates[i]!*100).toFixed(2))+'%"')
      expect(row).toContain(run.fingerprint)
    }
    console.log(factor,'C 页面',headline,'API 与下载',run.results.C.metrics!.cost,'节费率',run.results.C.savings_rate)
  })
}
