import { ChevronDown, SlidersHorizontal } from 'lucide-react'
import { clock, fmt, slots } from '../model'
import type { Order } from '../model'
import type { Event, Inputs, Reserve, Window } from './types'

function Quantity({name,value,set,unit='kW'}:{
  name:string; value:number; set:(n:number)=>void; unit?:string
}) {
  return <label className="quantity">{name}<span className="input">
    <input type="number" aria-label={name} min="0" step="any" value={Number.isFinite(value)?value:''}
      onChange={e=>set(e.target.valueAsNumber)}/>{unit}
  </span></label>
}

function Times({name,start,end,set}:Window & {name:string; set:(value:Window)=>void}) {
  return <div className="da-times">
    <select aria-label={name+'开始'} value={start} onChange={e=>set({start:+e.target.value,end})}>
      {slots.map(i=><option key={i} value={i}>{clock(i)}</option>)}
    </select>至
    <select aria-label={name+'结束'} value={end} onChange={e=>set({start,end:+e.target.value})}>
      {slots.map(i=><option key={i} value={i+1}>{clock(i+1)}</option>)}
    </select>
  </div>
}

export default function Controls({value:v,update,busy,run}:{
  value:Inputs; update:(next:Inputs)=>void; busy:boolean; run:()=>void
}) {
  const e=v.invitation, site=v.site, o=v.extra, b=site.battery
  function event(x:Partial<Event>){update({...v,invitation:{...e,...x}})}
  function extra(x:Partial<Order>){
    const next={...o,...x}
    next.demand_kwh=next.vehicle_kw*(next.departure-next.arrival)/4
    update({...v,extra:next})
  }
  function reserve(service:Reserve['service'], x:Partial<Reserve>){
    const other=e.reservations.filter(r=>r.service!==service)
    const r={service,start:e.start,end:e.end,kw:0,...e.reservations.find(r=>r.service===service),...x}
    event({reservations:[...other,{...r,kwh:r.kw*(r.end-r.start)/4}]})
  }
  const profile=(n:number)=>slots.map(i=>i>=44&&i<56?n:0)
  return <aside className="panel da-controls">
    <fieldset disabled={busy}>
      <h2><SlidersHorizontal/>邀约与假设</h2>
      <div className="da-group">
        <Times name="响应" {...e} set={event}/>
        <Quantity name="邀约功率" value={e.request_kw} set={request_kw=>event({request_kw})}/>
        <Quantity name="固定基线" value={e.baseline_kw} set={baseline_kw=>event({baseline_kw})}/>
        <div className="da-switch">{[true,false].map(reduce=>
          <button key={String(reduce)} aria-pressed={e.can_reduce===reduce} onClick={()=>event({can_reduce:reduce})}>
            {reduce?'允许减量':'必须足额'}</button>)}</div>
        {e.can_reduce&&<Quantity name="减量步长" value={e.step_kw} set={step_kw=>event({step_kw})}/>}
      </div>
      <div className="da-group">
        <h3>光伏与增单 <small>11:00–14:00 光伏</small></h3>
        <Quantity name="正常光伏" value={site.pv_kw[44]} set={n=>update({...v,site:{...site,pv_kw:profile(n)}})}/>
        <Quantity name="低光伏" value={v.low_pv_kw[44]} set={n=>update({...v,low_pv_kw:profile(n)})}/>
        <Quantity name="临单功率" value={o.vehicle_kw} set={n=>extra({vehicle_kw:n,port_kw:n})}/>
        <Times name="临单" start={o.arrival} end={o.departure}
          set={w=>extra({arrival:w.start,departure:w.end})}/>
        <div className="da-times">
          <input aria-label="临单编号" value={o.id} onChange={ev=>extra({id:ev.target.value})}/>
          <input aria-label="临单端口" value={o.port} onChange={ev=>extra({port:ev.target.value})}/>
          <small>{fmt(o.demand_kwh)} kWh</small>
        </div>
        <label className="da-check"><input type="checkbox" checked={v.normal_only}
          onChange={ev=>update({...v,normal_only:ev.target.checked})}/>只看正常样本</label>
      </div>
      <details>
        <summary>储能与上调预留<ChevronDown/></summary>
        <div className="da-group">
          <Quantity name="放电上限" value={b.discharge_kw}
            set={discharge_kw=>update({...v,site:{...site,battery:{...b,discharge_kw}}})}/>
          {(['调峰','调频'] as const).map(service=>{
            const r=e.reservations.find(r=>r.service===service)
            return <div key={service}>
              <label className="da-check"><input type="checkbox" checked={!!r}
                onChange={()=>r?event({reservations:e.reservations.filter(x=>x!==r)}):reserve(service,{})}/>
                {service}预留 {r&&fmt(r.kwh,4)+' kWh'}</label>
              {r&&<><Times name={service} {...r} set={w=>reserve(service,w)}/>
                <Quantity name={service+'功率'} value={r.kw} set={kw=>reserve(service,{kw})}/></>}
            </div>
          })}
          <p>仅支持窗内同时满调用。预留按功率乘时长计入放电，从本次削减中扣除。</p>
        </div>
      </details>
      <div className="da-group">
        <label className="da-check"><input type="checkbox" checked={v.model_requested}
          onChange={ev=>update({...v,model_requested:ev.target.checked})}/>启用模型 API 评议</label>
        <p>{v.model_requested?'同意发送模拟汇总数字给服务端配置的模型。请勿输入实站数据。接口不可用时回退本地规则。':
          '离线模式，仅使用本地规则和独立复核。'}</p>
        <button className="primary" disabled={busy} onClick={run}>{busy?'处理中…':'重新协作计算'}</button>
      </div>
    </fieldset>
    <div className="da-notes">
      <h3>站点约束</h3>
      <p>负荷 {site.base_kw[0]} kW · 并网 ≤ {site.grid_limit_kw[0]} kW<br/>仅余光充储，禁止反送与同时充放。</p>
      <p>电池 {b.capacity_kwh} kWh · 电量 {fmt(b.capacity_kwh*b.min_soc)}–{fmt(b.capacity_kwh*b.max_soc)} kWh<br/>
        首末 {fmt(b.capacity_kwh*b.initial_soc)} kWh · 充 / 放 {b.charge_kw} / {b.discharge_kw} kW<br/>
        充 / 放效率 {fmt(100*b.eta_charge)}% / {fmt(100*b.eta_discharge)}%</p>
      {site.orders.map(x=><p key={x.id}>{x.id} · {x.port} · {x.demand_kwh} kWh<br/>
        {clock(x.arrival)}–{clock(x.departure)} 占用，随到随充</p>)}
    </div>
  </aside>
}
