import { useState } from 'react'
import { BarChart3, CarFront, CircleCheck, CircleHelp, Gauge, Sun, Wallet } from 'lucide-react'
import { clock, fmt, keys, labels, money, percent, states } from './model'
import type { Key, Run } from './model'

export default function Summary({run,active,t,choose,show}:{
  run:Run;active:Key;t:number;choose:(key:Key)=>void;show:()=>void
}){
  const [tip,setTip]=useState('')
  const r=run.results[active], m=r.metrics
  const scale=Math.max(0,...keys.map(k=>run.results[k].metrics?.cost??0))
  const stats=m && r.plan ? [
    {icon:Wallet,label:'累计电费',value:money(m.cumulative_cost[t])+' 元',
     note:'00:00 至 '+clock(t+1)+'，各时段购电功率 × 电价 × 0.25 小时求和。'},
    {icon:Gauge,label:'购电峰值',value:fmt(m.peak_kw)+' kW',
     note:'全天 96 段的最大平均购电功率，首次出现在 '+clock(r.plan.grid_kw.indexOf(m.peak_kw))+'。'},
    {icon:Sun,label:'光伏消纳率',value:percent(m.utilization),
     note:'全天已利用光伏电量除以可发电量。无光伏时不适用。'},
    {icon:CarFront,label:'按时充完',value:run.scenario.orders.length?m.completed+' / '+run.scenario.orders.length:'无订单',
     note:'离站前交付全部需求的车辆数 / 订单总数，未交付 '+fmt(m.unmet_kwh)+' kWh。'}
  ]:[]
  return <section className="panel summary">
    <div className="summary-head"><h2><BarChart3/>策略对比</h2>
      <button className="text" onClick={show}>查看汇总</button></div>
    <div className="bill">
      <div>全天购电费 <small>· {active} {labels[active]}</small></div>
      {m ? <>
        <strong>{money(m.cost)}</strong> 元
        <div className="saving">{active==='A'?'基准策略':r.savings===null?'基准不可行，无法计算节费':
          '比 A '+(r.savings>=0?'节省 ':'增加 ')+money(Math.abs(r.savings))+' 元'+
          (r.savings_rate===null?'':'（'+percent(Math.abs(r.savings_rate))+'）')}</div>
      </>:<div className="fault">{states[r.status]}</div>}
    </div>
    <div className="costs">
      {keys.map(k=>{
        const item=run.results[k],cost=item.metrics?.cost
        return <button key={k} className={active===k?'current':''} onClick={()=>choose(k)} title={item.message}>
          <span>{k}　{labels[k]}</span><b>{cost===undefined?states[item.status]:money(cost)+' 元'}</b>
          <i><i style={{width:(scale && cost?100*cost/scale:0)+'%'}}/></i>
          {item.status==='feasible' && <small>{item.message}</small>}
        </button>
      })}
    </div>
    {m && <div className="stats">
      {stats.map(({icon:Icon,label,value,note})=><div key={label}>
        <button onClick={()=>setTip(tip===label?'':label)} aria-expanded={tip===label}>
          <Icon/>{label}<CircleHelp/><b>{value}</b></button>
        {tip===label && <p>{note}</p>}
      </div>)}
      <div className="verified"><CircleCheck/>独立复核通过 · {r.message}</div>
    </div>}
    <p className="scope">{run.scope}</p>
  </section>
}
