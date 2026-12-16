import { useState } from 'react'
import { BatteryCharging, CarFront, ChartNoAxesCombined, ChevronDown, CirclePlus, SlidersHorizontal, X } from 'lucide-react'
import { clock, fmt, slots, tariff } from './model'
import type { Battery, Order, Scenario, Series } from './model'

function Time({value, onChange, end=false, label}: {
  value:number; onChange:(v:number)=>void; end?:boolean; label:string
}) {
  return <select value={value} aria-label={label} onChange={e=>onChange(+e.target.value)}>
    {slots.map(i=>i+Number(end)).map(t=><option key={t} value={t}>{clock(t)}</option>)}
  </select>
}

function NumberField({value, onChange, label, unit}: {
  value:number; onChange:(v:number)=>void; label:string; unit:string
}) {
  return <label className="quantity"><span>{label}</span>
    <span className="input"><input aria-label={label} type="number" min="0" step="any"
      value={Number.isFinite(value)?value:''} onChange={e=>onChange(e.target.valueAsNumber)}/>{unit}</span>
  </label>
}

const profiles:Record<Series,string> = {
  price:'分时电价', pv_kw:'可用光伏', base_kw:'基础负荷', grid_limit_kw:'并网限额'
}
const batteryFields:Record<keyof Battery, string> = {
  capacity_kwh:'额定容量',charge_kw:'最大充电',discharge_kw:'最大放电',
  min_soc:'最低 SOC',max_soc:'最高 SOC',initial_soc:'日初 SOC',final_soc:'日末 SOC',
  eta_charge:'充电效率',eta_discharge:'放电效率'
}

function Profile({s, update}:{s:Scenario; update:(s:Scenario)=>void}) {
  const [field,setField]=useState<Series>('price')
  const [start,setStart]=useState(0), [end,setEnd]=useState(96)
  const [amount,setAmount]=useState(0)
  const values=s[field]
  const changes=slots.filter(i=>!i || values[i-1]!==values[i])
  const unit=field==='price'?'元/kWh':'kW'
  function apply(){
    update({...s,[field]:values.map((x,t)=>start<=t && t<end ? amount : x)})
  }
  return <div className="profile">
    <select value={field} aria-label="时序类型" onChange={e=>{
      setField(e.target.value as Series);setStart(0);setEnd(96);setAmount(0)
    }}>
      {(Object.keys(profiles) as Series[]).map(k=><option value={k} key={k}>{profiles[k]}</option>)}
    </select>
    <div className="bands">
      {changes.map((t,i)=><button key={t} onClick={()=>{
        setStart(t);setEnd(changes[i+1]??96);setAmount(values[t])
      }}><span>{clock(t)} – {clock(changes[i+1]??96)}</span>
        <b>{field==='price'?tariff(values[t]):fmt(values[t])} {unit}</b></button>)}
    </div>
    <div className="times"><Time label="起始时段" value={start} onChange={setStart}/> 至
      <Time label="结束时段" value={end} onChange={setEnd} end/></div>
    <NumberField label="区间数值" unit={unit} value={amount} onChange={setAmount}/>
    <button className="outline full" onClick={apply}
      disabled={start>=end || !Number.isFinite(amount) || amount<0}>应用到所选时段</button>
  </div>
}

export default function Editor({s,update}:{s:Scenario;update:(s:Scenario)=>void}) {
  function change(i:number,patch:Partial<Order>){
    update({...s,orders:s.orders.map((o,j)=>i===j ? {...o,...patch} : o)})
  }
  function add(){
    let n=1
    while(s.orders.some(o=>o.id==='EV-'+n || o.port==='P'+n)) n++
    update({...s,orders:[...s.orders,{id:'EV-'+n,port:'P'+n,arrival:32,departure:64,
      vehicle_kw:10,port_kw:10,demand_kwh:20}]})
  }
  return <aside className="panel editor">
    <h2><SlidersHorizontal/>场景参数</h2>
    <details open>
      <summary><CarFront/>车辆订单 <small>{s.orders.length}</small><ChevronDown/></summary>
      <div className="orders">
        {s.orders.map((o,i)=><div className="order" key={o.id}>
          <div className="order-head"><b>{o.id}</b><span>端口 {o.port}</span>
            <button className="icon" aria-label={'移除 '+o.id} onClick={()=>update({...s,
              orders:s.orders.filter((_,j)=>j!==i)})}><X/></button></div>
          <div className="pair">
            <label>到站<Time label={o.id+' 到站'} value={o.arrival} onChange={v=>change(i,{arrival:v})}/></label>
            <label>离站<Time label={o.id+' 离站'} value={o.departure} onChange={v=>change(i,{departure:v})} end/></label>
          </div>
          <NumberField value={o.demand_kwh} onChange={v=>change(i,{demand_kwh:v})} label="用电需求" unit="kWh"/>
          <details className="limits">
            <summary>功率上限 {fmt(Math.min(o.vehicle_kw,o.port_kw))} kW <ChevronDown/></summary>
            <NumberField label="车辆上限" unit="kW" value={o.vehicle_kw} onChange={v=>change(i,{vehicle_kw:v})}/>
            <NumberField label="端口上限" unit="kW" value={o.port_kw} onChange={v=>change(i,{port_kw:v})}/>
          </details>
        </div>)}
        <button className="add" onClick={add} disabled={s.orders.length>=64}><CirclePlus/>添加订单</button>
      </div>
    </details>
    <details>
      <summary><ChartNoAxesCombined/>电价与功率曲线<ChevronDown/></summary>
      <Profile s={s} update={update}/>
    </details>
    <details>
      <summary><BatteryCharging/>储能设备 <span>{fmt(s.battery.capacity_kwh)} kWh</span><ChevronDown/></summary>
      <div className="battery">
        {(Object.keys(batteryFields) as (keyof Battery)[]).map(k=>{
          const unit=k.endsWith('_kwh')?'kWh':k.endsWith('_kw')?'kW':'%'
          const factor=unit==='%'?100:1
          return <NumberField key={k} label={batteryFields[k]} value={s.battery[k]*factor} unit={unit}
            onChange={v=>update({...s,battery:{...s.battery,[k]:v/factor}})}/>
        })}
      </div>
    </details>
  </aside>
}
