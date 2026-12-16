export const keys = ['A', 'B', 'C'] as const
export type Key = typeof keys[number]
export const labels = { A: '随到随充', B: '储能优化', C: '车储联合' }
export const states: Record<string, string> = {
  optimal: '已证明最优', rule: '规则计划', feasible: '尚未证明最优',
  timeout: '超时未找到方案', infeasible: '计划不可行', invalid: '复核失败', error: '求解异常',
}
export const slots = Array.from({length:96}, (_,i)=>i)
export const clock = (i: number) =>
  String(Math.floor(i / 4)).padStart(2, '0') + ':' + String(i % 4 * 15).padStart(2, '0')
export const fmt = (n:number, digits = 2) => String(Number(n.toFixed(digits)))
// Preserve nonzero test bills that would otherwise be indistinguishable from zero.
export const money = (value:number) =>
  value!==0 && Math.abs(value)<0.005 ? Number(value.toPrecision(8)).toExponential() : value.toFixed(2)
export const tariff = (value:number) =>
  Number(value.toFixed(2))===value ? value.toFixed(2) : String(value)
export const percent = (x: number | null) => x === null ? '不适用' : fmt(100 * x) + '%'
export type Battery = {
  capacity_kwh: number; min_soc:number; max_soc:number; initial_soc:number; final_soc:number
  charge_kw:number; discharge_kw:number; eta_charge:number; eta_discharge:number
}
export type Order = { id:string; port:string; arrival:number; departure:number; demand_kwh:number; vehicle_kw:number; port_kw:number }
export type Series = 'base_kw'|'pv_kw'|'price'|'grid_limit_kw'
export type Scenario = Record<Series, number[]> & { version:1; name:string; battery:Battery; orders:Order[] }
export type Plan = {
  grid_kw:number[]; charge_kw:number[]; discharge_kw:number[]; curtailed_kw:number[]
  energy_kwh:number[]; vehicles_kw: Record<string,number[]>
}
export type Metrics = {
  cost:number; purchased_kwh:number; peak_kw:number; utilization:number|null;
  delivered_kwh:Record<string,number>; completed:number; unmet_kwh:number;
  pv_used_kw:number[]; cumulative_cost:number[]
}
export type Result = {
  status:string; message:string; plan: Plan|null; metrics:Metrics|null; savings:number|null; savings_rate:number|null
}
export type Run = {
  version:string; solver:string; scope:string; scenario: Scenario; fingerprint:string; results: Record<Key,Result>
}

export async function api<T>(path:string, data?:unknown):Promise<T> {
  const response = await fetch('/api/' + path, data === undefined ? {} : {
    method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify(data),
  })
  const body = await response.json()
  if (!response.ok) {
    const detail=body.detail
    if (Array.isArray(detail)) throw Error(detail.map(item=>
      [item.loc?.join('.'),item.msg].filter(Boolean).join(' ')).join('；'))
    throw Error(detail ?? '计算失败，请检查本机服务')
  }
  return body as T
}

export const evAt = (plan:Plan, i:number) =>
  Object.values(plan.vehicles_kw).reduce((total, series)=>total + series[i], 0)

type Cell = string | number | null
export function detailRows(run:Run, key:Key):Cell[][] {
  const {scenario:s} = run
  const {plan:p, metrics:m} = run.results[key]
  if (!p || !m) return []
  return slots.map(t => [
    key, clock(t), clock(t+1), s.price[t], s.grid_limit_kw[t], s.base_kw[t], s.pv_kw[t],
    p.grid_kw[t], m.pv_used_kw[t], p.curtailed_kw[t], p.charge_kw[t], p.discharge_kw[t],
    p.energy_kwh[t], p.energy_kwh[t+1], evAt(p,t), ...s.orders.map(o=>p.vehicles_kw[o.id][t]),
    p.grid_kw[t] * s.price[t] / 4, m.cumulative_cost[t], run.fingerprint
  ])
}
export const detailHeader = (s:Scenario) => [
  '策略','起始','结束','电价(元/kWh)','限额(kW)','基础(kW)','可发(kW)','购电(kW)','光伏利用(kW)',
  '弃光(kW)','储能充(kW)','储能放(kW)','期初(kWh)','期末(kWh)','车辆合计(kW)',
  ...s.orders.map(o=>o.id+'(kW)'), '时段费用(元)','累计费用(元)','场景 SHA256'
]
export function summary(run:Run):Cell[][] {
  return [
    ['策略','状态','说明','电费(元)','购电(kWh)','峰值(kW)','光伏消纳率','完成车辆','订单总数',
      '未交付(kWh)','比A节费(元)','节费率','场景 SHA256','版本','求解器'],
    ...keys.map(k => {
      const r=run.results[k], m=r.metrics
      return [k+' '+labels[k],states[r.status],r.message,m?.cost??null,m?.purchased_kwh??null,
        m?.peak_kw??null,m ? percent(m.utilization) : null,m?.completed??null,run.scenario.orders.length,
        m?.unmet_kwh??null,r.savings,r.savings_rate===null ? null : percent(r.savings_rate),
        run.fingerprint,run.version,run.solver]
    })
  ]
}

function download(name:string, data:string, type:string) {
  const a=document.createElement('a')
  a.href=URL.createObjectURL(new Blob([data],{type}))
  a.download=name
  a.click()
  setTimeout(()=>URL.revokeObjectURL(a.href), 1000)
}
export function saveJson(value:unknown, name:string) {
  download(name+'.json', JSON.stringify(value,null,2), 'application/json')
}
export function saveCsv(rows:Cell[][], name:string) {
  const text=rows.map(row=>row.map(x=>
    typeof x==='number' ? String(x) : '"' + (x??'').replaceAll('"','""') + '"'
  ).join(',')).join('\r\n')
  download(name+'.csv','\uFEFF'+text,'text/csv;charset=utf-8')
}
