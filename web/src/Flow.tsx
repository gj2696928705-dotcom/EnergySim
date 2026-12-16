import { BatteryCharging, Building2, CarFront, Sun, UtilityPole, Zap } from 'lucide-react'
import type { LucideIcon } from 'lucide-react'
import { evAt, fmt, percent } from './model'
import type { Plan, Scenario } from './model'

const colors=['#d89014','#3885dc','#546dd1','#0b9e83','#8356ce']
function Node({x,y,id,icon:Icon,name,value,sub}:{
  x:number;y:number;id:number;icon:LucideIcon;name:string;value:number;sub?:string
}) {
  const color=colors[id]
  return <g transform={'translate('+x+' '+y+')'}>
    <rect width="182" height="77" rx="13" fill="#fff" stroke="#d5e3e3" filter="url(#shadow)"/>
    <rect x="13" y="17" width="42" height="42" rx="11" fill={color} opacity=".105"/>
    <Icon x={21} y={25} size={26} strokeWidth={1.85} color={color}/>
    <text x="66" y="29" fontSize="14" fontWeight="550" fill="#415362">{name}</text>
    <text x="66" y="56" fontSize="23" fontWeight="680" fill="#182f3c">{fmt(value)}
      <tspan dx="5" fontSize="13" fontWeight="500" fill="#687c8b">kW</tspan></text>
    {sub && <text x="91" y="98" textAnchor="middle" fontSize="14" fill="#694caf">{sub}</text>}
  </g>
}

function Link({id,name,d,kw}:{id:number;name:string;d:string;kw:number}){
  const active=kw>1e-6
  const color=active?colors[id]:'#cbd7df'
  return <g><title>{name} · {fmt(kw)} kW</title>
    <path d={d} stroke="transparent" strokeWidth="18" fill="none"/>
    <path d={d} stroke={color} strokeWidth={active?Math.min(8,2+Math.sqrt(kw)*.72):2}
      strokeDasharray={active?undefined:'5 5'} fill="none" markerEnd={active?'url(#arrow'+id+')':undefined}/>
    {active && <path className="travel" d={d} stroke="#ffffffa0" strokeWidth="2.4"
      strokeDasharray="7 18" fill="none"/>}
  </g>
}

export default function Flow({s,p,t}:{s:Scenario;p:Plan;t:number}) {
  const cars=evAt(p,t)
  const charge=p.charge_kw[t], discharge=p.discharge_kw[t], energy=p.energy_kwh[t+1]
  const soc=s.battery.capacity_kwh?percent(energy/s.battery.capacity_kwh):'不适用'
  // Accounting convention for the display only: serve the building before EVs.
  const toEV=Math.min(cars, Math.max(0,s.pv_kw[t]-s.base_kw[t]))
  return <>
    <div className="diagram">
      <svg viewBox="0 0 660 320" role="img" aria-label="场站能量流">
        <defs>
          <filter id="shadow" x="-20%" y="-20%" width="140%" height="155%">
            <feDropShadow dx="0" dy="3" stdDeviation="4" floodOpacity=".045" floodColor="#102f41" />
          </filter>
          {colors.map((color,i)=><marker key={color} id={'arrow'+i} markerWidth="10" markerHeight="10"
            viewBox="0 0 10 10" refX="8" refY="5" orient="auto" markerUnits="userSpaceOnUse">
            <path d="M0 0 L10 5 L0 10Z" fill={color}/></marker>)}
        </defs>
        <Link id={0} name="光伏利用" kw={s.pv_kw[t]-p.curtailed_kw[t]} d="M202 66 H240 Q257 66 257 83 V100 Q257 119 276 119 H292"/>
        <Link id={1} name="购电" kw={p.grid_kw[t]} d="M202 191 H240 Q257 191 257 174 V165 Q257 148 274 148 H292"/>
        <Link id={2} name="基础负荷" kw={s.base_kw[t]} d="M359 119 H384 Q403 119 403 100 V83 Q403 66 420 66 H454"/>
        <Link id={3} name="车辆充电" kw={cars} d="M359 148 H386 Q403 148 403 165 V174 Q403 191 420 191 H454"/>
        <Link id={4} name={discharge?'放电':'充电'} kw={charge+discharge}
          d={discharge?'M330 210 V167':'M330 167 V207'}/>
        <circle cx="330" cy="133.5" r="40" fill="#c3eae4" opacity=".6"/>
        <circle cx="330" cy="133.5" r="32" fill="#087f75"/>
        <Zap x={313} y={116.5} size={34} strokeWidth={1.8} color="white"/>
        <Node x={20} y={27.5} id={0} icon={Sun} name="可用光伏" value={s.pv_kw[t]}/>
        <Node x={20} y={152.5} id={1} icon={UtilityPole} name="电网购电" value={p.grid_kw[t]}/>
        <Node x={458} y={27.5} id={2} icon={Building2} name="基础负荷" value={s.base_kw[t]}/>
        <Node x={458} y={152.5} id={3} icon={CarFront} name="车辆充电" value={cars}/>
        <Node x={239} y={211} id={4} icon={BatteryCharging}
          name={'储能 · '+(charge>1e-6?'充电':discharge>1e-6?'放电':'待机')}
          value={charge+discharge} sub={'期末 SOC '+soc}/>
      </svg>
    </div>
    <div className="distribution" title="图中按基础负荷优先分配光伏，余量再供车辆和储能">
      <Sun/>光伏分配 <span>供基础 <b>{fmt(Math.min(s.base_kw[t],s.pv_kw[t]))}</b></span>
      <span>供车 <b>{fmt(toEV)}</b></span><span>充储 <b>{fmt(charge)}</b></span>
      <span>弃光 <b>{fmt(p.curtailed_kw[t])}</b></span> kW
    </div>
  </>
}
