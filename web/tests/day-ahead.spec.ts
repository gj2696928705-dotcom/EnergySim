import { expect, test, type Page } from '@playwright/test'
import { readFile } from 'node:fs/promises'

const path='/?view=day-ahead'
const confirm=(p:Page)=>p.getByRole('button',{name:/确认所选/})
const choose=(p:Page,index=0)=>p.locator('.da-candidates button').nth(index).click()
const result=(p:Page)=>p.locator('.da-kpis strong').last()

async function selection(page:Page){
  const done=page.waitForResponse('**/day-ahead/select')
  await choose(page)
  await expect(confirm(page)).toBeEnabled()
  return (await done).json()
}

async function solve(page:Page){
  const done=page.waitForResponse(r=>r.url().endsWith('/day-ahead/stream'))
  await page.getByRole('button',{name:'重新协作计算'}).click()
  const response=await done
  expect(response.ok()).toBe(true)
  await expect(page.locator('.da-decision')).toContainText('本次计算')
  expect(response.headers()['content-type']).toContain('text/event-stream')
  // Chromium does not retain response bodies for live event streams.
  const download=page.waitForEvent('download')
  await page.getByText('导出复核 JSON').click()
  return JSON.parse(await readFile(await (await download).path(),'utf8'))
}

test.beforeEach(async({page})=>{
  page.on('pageerror',error=>{throw error})
  await page.goto(path)
  await expect(result(page)).toHaveText('4 kW')
})

test('同一储能曲线四景回放、原提案与真实下载',async({page})=>{
  await expect(page.locator('.da-risk tr')).toHaveCount(5)
  await expect(page.locator('.da-risk p')).toContainText('缺 3.85 kWh')
  await expect(page.locator('.da-risk p')).toContainText('缺 7.9 kWh')
  await expect(page.locator('.da-trace li')).toHaveCount(10)
  const roles=page.locator('.da-role')
  await expect(roles).toHaveCount(5)
  for(let i=0;i<5;i++){
    await expect(roles.nth(i)).toBeInViewport({ratio:1})
    await roles.nth(i).click()
    await expect(page.getByRole('dialog')).toContainText(i>1?'上游':'依据')
    await page.getByRole('button',{name:'关闭'}).click()
  }
  await page.getByLabel('回放情景').selectOption('低光伏且增单')
  await expect(page.locator('.da-stats')).toContainText('电费 174.28 元')
  await expect(page.locator('.da-stats')).toContainText('交付 45 kWh')
  await expect(page.locator('.da-readout')).toContainText('净削减 4 kW')
  await page.getByText('逐时明细').click()
  await expect(page.locator('dialog tbody tr')).toHaveCount(96)
  await page.locator('dialog tbody tr').nth(80).click()
  await expect(page.locator('.da-readout')).toContainText('20:00')
  await page.getByRole('button',{name:'正常原案 8 kW'}).click()
  await expect(page.locator('.da-stats')).toContainText('164.56 元')
  const dl=page.waitForEvent('download')
  await page.getByText('导出复核 JSON').click()
  const report=JSON.parse(await readFile(await (await dl).path(),'utf8'))
  expect(report.recommended_kw).toBe(4)
  expect(report.rounds[1].plans['仅增单'].energy_kwh).toHaveLength(97)
  expect(report.rounds[1].plans['仅增单'].charge_kw).toEqual(report.rounds[1].plans['正常'].charge_kw)
  await page.getByRole('link',{name:'策略对比'}).click()
  await expect(page.locator('.bill strong')).toHaveText('132.56')
  await page.getByRole('link',{name:'日前协作'}).click()
  await expect(result(page)).toHaveText('4 kW')
})

test('改参、强制 5 和 8 驳回、4 通过、缺景禁确认',async({page})=>{
  for(const [low,cap,amount] of [[16,5.265,5],[14,3.24,3],[15,4.05,4]]){
    await page.getByLabel('低光伏').fill(String(low))
    await expect(confirm(page)).toHaveCount(0)
    await solve(page)
    await expect(result(page)).toHaveText(amount+' kW')
    await expect(page.locator('.da-kpis')).toContainText(cap+' kW')
  }
  await page.getByText('必须足额').click()
  for(const amount of [8,5,4]){
    await page.getByLabel('邀约功率').fill(String(amount))
    await solve(page)
    await expect(result(page)).toHaveText(amount===4?'4 kW':'不参与')
    if(amount===4)await choose(page)
    await expect(confirm(page)).toHaveCount(amount===4?1:0)
  }
  await page.getByLabel('只看正常样本').check()
  await solve(page)
  await expect(page.locator('.da-decision')).toContainText('情景不全')
  await expect(confirm(page)).toHaveCount(0)
  await page.getByRole('button',{name:'拒绝'}).click()
  await expect(page.locator('.da-actions')).toContainText('已记录拒绝')
})

test('恢复原值和同输入重算均废止旧确认，保留历史',async({page})=>{
  const request=page.waitForRequest('**/day-ahead/stream')
  const old=await solve(page)
  const {session}=(await request).postDataJSON()
  const selected=await selection(page)
  const invalid=async()=>{
    const response=await page.request.post('/api/day-ahead/decide',{data:{
      session,selected,plan_id:old.plan_id,digest:old.digest,revision:old.revision,action:'确认'
    }})
    expect(response.status()).toBe(409)
  }
  await page.getByLabel('临单功率').fill('4')
  const revised=page.waitForResponse('**/day-ahead/revise')
  await page.getByLabel('临单功率').fill('5')
  await revised
  await expect(confirm(page)).toHaveCount(0)
  await invalid()
  const latest=await solve(page)
  expect(latest.digest).toBe(old.digest)
  const same=await solve(page)
  expect(same.plan_id).not.toBe(latest.plan_id)
  await invalid()
  await page.getByLabel('方案历史').selectOption('1')
  await expect(confirm(page)).toHaveCount(0)
  await page.getByLabel('方案历史').selectOption('0')
  await page.getByRole('button',{name:'退回'}).click()
  await expect(page.locator('.da-actions')).toContainText('已记录退回')
})

test('页面先废止再校验，422 保留历史，纠正后仅新计划可确认',async({page})=>{
  const request=page.waitForRequest('**/day-ahead/stream')
  const old=await solve(page)
  const {session}=(await request).postDataJSON()
  const selected=await selection(page)
  const revised=page.waitForResponse('**/day-ahead/revise')
  await page.getByLabel('临单端口').fill('P01')
  await expect(confirm(page)).toHaveCount(0)
  const rejected=page.waitForResponse('**/day-ahead/stream')
  await page.getByRole('button',{name:'重新协作计算'}).click()
  const bad=await rejected
  expect(bad.status()).toBe(422)
  expect(bad.request().postDataJSON().revision).toBe((await (await revised).json()).revision)
  await expect(page.getByRole('alert')).toContainText('端口 P01 占用冲突')
  await expect(page.locator('.da-trace')).toContainText(old.plan_id.slice(0,8))
  await expect(confirm(page)).toHaveCount(0)
  const stale=await page.request.post('/api/day-ahead/decide',{data:{
    session,selected,revision:old.revision,digest:old.digest,plan_id:old.plan_id,action:'确认'
  }})
  expect(stale.status()).toBe(409)
  await page.getByLabel('临单端口').fill('P03')
  const fresh=await solve(page)
  expect(fresh.plan_id).not.toBe(old.plan_id)
  await page.getByLabel('方案历史').selectOption('1')
  await expect(page.locator('.da-trace')).toContainText(old.plan_id.slice(0,8))
  await expect(confirm(page)).toHaveCount(0)
  await page.getByLabel('方案历史').selectOption('0')
  await choose(page)
  await confirm(page).click()
  await expect(page.locator('.da-actions')).toContainText('已记录确认')
})

test('同一会话绕过页面直调无效输入时，页面的旧确认仍被服务端拦截',async({page})=>{
  const request=page.waitForRequest('**/day-ahead/stream')
  const old=await solve(page)
  const {session,inputs}=(await request).postDataJSON()
  await choose(page)
  await expect(confirm(page)).toBeEnabled()
  inputs.extra.id=inputs.site.orders[0].id
  const bad=await page.request.post('/api/day-ahead/stream',{data:{session,revision:old.revision,inputs}})
  expect(bad.status()).toBe(422)
  const result=page.waitForResponse('**/day-ahead/decide')
  await confirm(page).click()
  expect((await result).status()).toBe(409)
  await expect(confirm(page)).toHaveCount(0)
  await expect(page.locator('.da-actions')).not.toContainText('已记录确认')
  expect((await solve(page)).plan_id).not.toBe(old.plan_id)
  await choose(page)
  await expect(confirm(page)).toBeEnabled()
})

test('深浅切换无重算，保留确认和偏好，错误与降级可读',async({page},info)=>{
  const toggle=page.getByLabel('切换主题')
  let calls=0
  page.on('request',r=>{if(r.url().includes('/api/'))calls++})
  await page.screenshot({path:info.outputPath('light.png'),fullPage:true,animations:'disabled'})
  await toggle.click()
  await expect(toggle).toHaveAttribute('aria-pressed','true')
  await expect(page.locator('.da-replay canvas')).toBeVisible()
  await page.screenshot({path:info.outputPath('dark.png'),fullPage:true,animations:'disabled'})
  expect(calls).toBe(0)
  await choose(page)
  await confirm(page).click()
  await expect(page.locator('.da-actions')).toContainText('已记录确认')
  await toggle.click()
  await toggle.click()
  await expect(page.locator('.da-actions')).toContainText('已记录确认')
  expect(calls).toBe(2)
  await page.reload()
  await expect(toggle).toHaveAttribute('aria-pressed','true')
  await page.getByLabel('临单端口').fill('P01')
  await page.getByRole('button',{name:'重新协作计算'}).click()
  await expect(page.getByRole('alert')).toContainText('端口 P01 占用冲突')
  await expect(confirm(page)).toHaveCount(0)
  await toggle.click()
  await expect(page.getByRole('alert')).toBeVisible()
  await page.getByLabel('临单端口').fill('P03')
  // Keep browser tests offline even if the reused server has paid model access.
  // Real HTTP and circuit breaking are tested separately with the loopback provider.
  await page.route('**/day-ahead/stream',async route=>{
    const body=route.request().postDataJSON()
    expect(body.inputs.model_requested).toBe(true)
    body.inputs.model_requested=false
    const response=await route.fetch({postData:body})
    const [before,bodyText]=(await response.text()).split('event: report\ndata: ')
    const report=JSON.parse(bodyText)
    for(const p of report.proposals){
      p.opinion.source='降级为规则'
      p.opinion.fallback='模拟超时'
    }
    report.inputs.model_requested=true
    report.candidates[1].source='降级为规则'
    report.candidates[1].fallback='模拟超时'
    await route.fulfill({response,body:before+'event: report\ndata: '+JSON.stringify(report)+'\n\n'})
  })
  await page.getByLabel('启用模型 API 提案').check()
  await solve(page)
  await expect(page.locator('.da-mode')).toContainText('已降级为规则')
  await expect(result(page)).toHaveText('4 kW')
})

test('窄屏切换及预留叠加',async({page})=>{
  await page.setViewportSize({width:390,height:844})
  await page.getByText('调整参数与重新计算').click()
  await page.getByText('储能与上调预留').click()
  for(const role of ['调峰','调频']){
    await page.getByLabel(role+'预留').check()
    await page.getByLabel(role+'功率').fill('1')
  }
  await solve(page)
  await expect(result(page)).toHaveText('2 kW')
  await expect(page.locator('.da-readout')).toContainText('净削减 2 kW')
  await page.getByLabel('切换主题').click()
  expect(await page.evaluate(()=>document.body.scrollWidth)).toBeLessThanOrEqual(390)
})

test('人工改选同步切换曲线、明细和下载，确认后锁定选案',async({page})=>{
  await expect(page.getByText('请先选择方案')).toBeDisabled()
  await choose(page)
  await expect(confirm(page)).toContainText('4 kW')
  await page.getByLabel('回放情景').selectOption('低光伏且增单')
  await choose(page,1)
  await expect(result(page)).toHaveText('3 kW')
  await expect(page.getByLabel('回放情景')).toHaveValue('低光伏且增单')
  await expect(page.locator('.da-readout')).toContainText('购电 7 kW')
  await expect(page.locator('.da-readout')).toContainText('净削减 3 kW')
  await page.getByText('逐时明细').click()
  const row=page.getByRole('dialog').locator('tbody tr').nth(72)
  await expect(row.locator('td').nth(7)).toHaveText('7')
  await expect(row.locator('td').nth(9)).toHaveText('3')
  await row.click()
  await page.getByText('正常原案 8 kW').click()
  await expect(page.getByText('请返回共用计划')).toBeDisabled()
  await page.getByText('四景共用 3 kW').click()
  await confirm(page).click()
  await expect(page.locator('.da-actions')).toContainText('已记录确认 3 kW')
  await expect(page.locator('.da-candidates button').first()).toBeDisabled()
  const dl=page.waitForEvent('download')
  await page.getByText('导出复核 JSON').click()
  const report=JSON.parse(await readFile(await (await dl).path(),'utf8'))
  expect(report.summary).toEqual({initial_recommended_kw:4,selected_kw:3,decision_status:'确认',confirmed_kw:3})
  expect(report.reason).not.toContain('待人工选择')
  expect(report.selected.number).toBe(2)
  expect(report.selected.candidate_digest).toBe(report.candidates[1].candidate_digest)
  expect(report.selected.candidate_id).toBe(report.candidates[1].candidate_id)
  expect(report.decision.selected).toEqual(report.selected)
  expect(report.decision.session).toBeUndefined()
  expect(report.rounds[2].plans['正常'].grid_kw.slice(72,80)).toEqual(Array(8).fill(7))
  await solve(page)
  await page.getByLabel('方案历史').selectOption('1')
  await expect(page.locator('.da-actions')).toContainText('已记录确认 3 kW')
  await expect(page.locator('.da-readout')).toContainText('净削减 3 kW')
})

test('正负零原始请求摘要相同，确认后可下载规范的零',async({page})=>{
  const digests:string[]=[]
  for(const zero of ['0.0','-0.0']){
    await page.route('**/day-ahead/stream',async route=>{
      const request=route.request().postDataJSON()
      expect(request.inputs.site.pv_kw[0]).toBe(0)
      expect(request.inputs.model_requested).toBe(false)
      request.inputs.site.pv_kw[0]='test-zero-token'
      // Send the numeric token verbatim. JSON.stringify(-0) would send 0.
      const response=await route.fetch({postData:JSON.stringify(request).replace('"test-zero-token"',zero)})
      const body=await response.text()
      const serverReport=JSON.parse(body.split('event: report\ndata: ')[1])
      expect(Object.is(serverReport.inputs.site.pv_kw[0],-0)).toBe(false)
      digests.push(serverReport.digest)
      await route.fulfill({response,body})
    },{times:1})
    await solve(page)
    await choose(page)
    await expect(confirm(page)).toHaveText('确认所选 4 kW')
    await choose(page,1)
    await expect(confirm(page)).toHaveText('确认所选 3 kW')
    await confirm(page).click()
    await expect(page.locator('.da-actions')).toContainText('已记录确认 3 kW')
    const pending=page.waitForEvent('download')
    await page.getByText('导出复核 JSON').click()
    const report=JSON.parse(await readFile(await (await pending).path(),'utf8'))
    expect(report.digest).toBe(digests.at(-1))
    expect(report.inputs.site.pv_kw[0]).toBe(0)
    expect(report.summary).toEqual({initial_recommended_kw:4,selected_kw:3,decision_status:'确认',confirmed_kw:3})
    expect(report.selected).toEqual(report.decision.selected)
    expect(report.selected.candidate_digest).toBe(report.candidates[1].candidate_digest)
  }
  expect(digests).toHaveLength(2)
  expect(digests[0]).toBe(digests[1])
})

test('在途事件不发布旧决定，断流后只在手动重算时恢复',async({page})=>{
  await choose(page)
  await expect(confirm(page)).toBeEnabled()
  let calls=0
  await page.route('**/day-ahead/stream',async route=>{
    calls++
    const response=await route.fetch()
    const body=(await response.text()).split('event: report')[0]
    await route.fulfill({response,body})
  },{times:1})
  await page.getByRole('button',{name:'重新协作计算'}).click()
  await expect(page.getByRole('alert')).toContainText('协作流中断')
  await expect(confirm(page)).toHaveCount(0)
  expect(calls).toBe(1)
  await solve(page)
  await choose(page,1)
  await expect(confirm(page)).toBeEnabled()
})
