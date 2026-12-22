import { useRef, useState } from 'react'
import { X } from 'lucide-react'
import Chart from '../Chart'
import { clock, evAt, fmt, money, slots } from '../model'
import type { Report, Round } from './types'

export default function Replay({report:r,dark,current,original,preview}:{
  report:Report; dark:boolean; current:Round; original:boolean; preview:(normal:boolean)=>void
}) {
  const [name,setName]=useState('正常')
  const event=r.inputs.invitation
  const [t,seek]=useState(event.start)
  const dialog=useRef<HTMLDialogElement>(null)
  const row=original?r.rounds[0]:current, p=row.plans[name], m=row.audit.metrics[name]
  const s=r.forecast.samples[name].scenario
  function reduction(i:number) {
    return i>=event.start&&i<event.end?fmt(event.baseline_kw-p.grid_kw[i]-r.grid.reserved_kw[i],4):'—'
  }
  return <section className="da-replay panel">
    <div className="da-line">
      <div className="da-switch">
        {r.rounds[0].audit.passed&&<button aria-pressed={row.scope==='normal'}
          onClick={()=>{preview(true);setName('正常')}}>正常原案 {r.rounds[0].kw} kW</button>}
        {current.scope==='common'&&<button aria-pressed={!original}
          onClick={()=>preview(false)}>四景共用 {current.kw} kW</button>}
      </div>
      <select aria-label="回放情景" value={name} onChange={e=>setName(e.target.value)}>
        {Object.keys(row.plans).map(key=><option key={key}>{key}</option>)}
      </select>
    </div>
    <div className="da-stats">
      <span>购电 {fmt(m.purchased_kwh)} kWh</span><span>电费 {money(m.cost)} 元</span>
      <span>峰值 {fmt(m.peak_kw)} kW</span>
      <span>交付 {fmt(Object.values(m.delivered_kwh).reduce((n,v)=>n+v,0))} kWh</span>
      <span>日末 {fmt(p.energy_kwh[96],4)} kWh</span>
    </div>
    <Chart s={s} p={p} t={t} seek={seek} dark={dark} details={()=>dialog.current?.showModal()}/>
    <div className="da-readout">
      <b>{clock(t)}–{clock(t+1)}</b>
      <span>购电 {fmt(p.grid_kw[t])} kW</span>
      <span>净削减 {reduction(t)} kW</span>
      <span>储能 {fmt(p.energy_kwh[t],4)} → {fmt(p.energy_kwh[t+1],4)} kWh</span>
      <input type="range" min={0} max={95} value={t} aria-label="日前时刻" onChange={e=>seek(+e.target.value)}/>
    </div>
    <dialog ref={dialog}>
      <div className="modal-head"><h2>{name} · {row.kw} kW</h2>
        <button aria-label="关闭" onClick={()=>dialog.current?.close()}><X/></button></div>
      <div className="snapshot">15 分钟 · 功率 kW · 电量 kWh · 净削减已扣上调预留</div>
      <div className="table"><table><thead><tr>
        {['起始','基础','可发','车辆','充储','放电','弃光','购电','预留','净削减','期初','期末'].map(k=><th key={k}>{k}</th>)}
      </tr></thead><tbody>{slots.map(i=>
        <tr key={i} className={i===t?'selected':''} onClick={()=>{seek(i);dialog.current?.close()}}>
          <td>{clock(i)}</td>
          {[s.base_kw[i],s.pv_kw[i],evAt(p,i),p.charge_kw[i],p.discharge_kw[i],p.curtailed_kw[i],
            p.grid_kw[i],r.grid.reserved_kw[i],reduction(i),p.energy_kwh[i],p.energy_kwh[i+1]].map((v,j)=>
              <td key={j}>{typeof v==='number'?fmt(v,6):v}</td>)}
        </tr>)}</tbody></table></div>
    </dialog>
  </section>
}
