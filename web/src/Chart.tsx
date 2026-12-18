import { useEffect, useRef } from 'react'
import { init, use } from 'echarts/core'
import { LineChart } from 'echarts/charts'
import { TooltipComponent, GridComponent } from 'echarts/components'
import { CanvasRenderer } from 'echarts/renderers'
import { Activity, Table2 } from 'lucide-react'
import { clock, evAt, fmt, slots } from './model'
import type { Plan, Scenario } from './model'

use([LineChart, TooltipComponent, GridComponent, CanvasRenderer])

const seriesNames=['可用光伏','电网购电','车辆充电','储能净放电','SOC']
const lightColors=['#db951a','#3885dc','#0b9e83','#8356ce','#7b8e99']
const darkColors=['#ffc55e','#69b6ff','#41d6b0','#ba9bff','#c2d0da']

export default function Chart({s,p,t,seek,details,dark=false}:{
  s:Scenario; p:Plan; t:number; seek:(t:number)=>void; details:()=>void; dark?:boolean
}) {
  const chart=useRef<HTMLDivElement>(null)
  const colors=dark?darkColors:lightColors
  useEffect(()=>{
    const el=chart.current!
    const view=init(el)
    const label=dark?'#b3c9d6':'#6b7f8a', line=dark?'#395665':'#e5ebef'
    const history=[s.pv_kw,p.grid_kw,slots.map(i=>evAt(p,i)),slots.map(i=>p.discharge_kw[i]-p.charge_kw[i])]
    const data:(number|null)[][]=history.map(row=>[...row,row[95]])
    data.push(p.energy_kwh.map(x=>s.battery.capacity_kwh?100*x/s.battery.capacity_kwh:null))
    view.setOption({
      animation:false, color:colors,grid:{left:47,right:53,top:18,bottom:32},
      textStyle:{fontFamily:'Segoe UI, Microsoft YaHei, sans-serif'},
      tooltip:{trigger:'axis',confine:true,renderMode:'richText',
        valueFormatter:(x:number)=>x===null?'不适用':fmt(x)},
      xAxis:{type:'category',data:Array.from({length:97},(_,i)=>clock(i)),boundaryGap:false,
        axisTick:{show:false},axisLine:{lineStyle:{color:line}},
        axisLabel:{interval:15,color:label,fontSize:11}},
      yAxis:[{type:'value',splitNumber:4,axisLabel:{color:label,fontSize:11},
        splitLine:{lineStyle:{color:line,type:'dashed'}}},
        {type:'value',min:0,max:100,interval:25,splitLine:{show:false},
          axisLabel:{formatter:'{value}%',color:label,fontSize:11}}],
      series:seriesNames.map((name,i)=>({
        name,type:'line',data:data[i],step:i===4?false:'end',yAxisIndex:i===4?1:0,
        showSymbol:false,lineStyle:{width:i===4?1.8:2.2,type:i===4?'dashed':'solid'},
        ...(i===0?{areaStyle:{opacity:.09}}:{})
      }))
    })
    const observer=new ResizeObserver(()=>view.resize())
    observer.observe(el)
    return ()=>{observer.disconnect();view.dispose()}
  },[s,p,dark,colors])
  return <section className="panel chart">
    <div className="chart-head"><h2><Activity/>全天功率与 SOC</h2>
      <div className="legend">{seriesNames.map((n,i)=><span key={n}>
        <i style={{borderColor:colors[i],borderStyle:i===4?'dashed':'solid'}}/>{n}</span>)}</div>
      <button className="text" onClick={details}><Table2/>逐时明细</button>
    </div>
    <div className="plot">
      <div ref={chart} className="canvas" onClick={e=>{
        const el=e.currentTarget, dx=e.clientX-el.getBoundingClientRect().left-47
        seek(Math.max(0,Math.min(95,Math.floor(dx/(el.clientWidth-100)*96))))
      }}/>
      <div className="marker-track"><div style={{left:t/96*100+'%'}}/></div>
    </div>
    <div className="vehicle-title">逐车充电时间表 <span>浅色为可用时段，深色为充电时段</span></div>
    {s.orders.map(o=><div className="schedule" key={o.id}>
      <b>{o.id}</b>
      <div className="bars">
        {slots.map(i=>{
          const power=p.vehicles_kw[o.id][i]
          return <button key={i} className={(power>1e-6?'on':i>=o.arrival&&i<o.departure?'available':'')+(t===i?' active':'')}
            tabIndex={-1} title={o.id+' '+clock(i)+' · '+fmt(power)+' kW'} onClick={()=>seek(i)}/>
        })}
      </div>
      <small>{fmt(p.vehicles_kw[o.id][t])} kW</small>
    </div>)}
  </section>
}
