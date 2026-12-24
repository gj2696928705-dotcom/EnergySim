import { useRef, useState } from 'react'
import { ArrowRight, CloudSun, GitBranch, ListChecks, Network, Route, ShieldCheck, X } from 'lucide-react'
import { clock, fmt } from '../model'
import type { Inputs, Proposal, Report } from './types'

const roles=[
  {name:'预测', icon:CloudSun, next:'调度、风控'},
  {name:'电网', icon:Network, next:'调度、风控'},
  {name:'调度', icon:Route, next:'风控'},
  {name:'风控', icon:ShieldCheck, next:'总管、调度'},
  {name:'总管', icon:ListChecks, next:'人工决定'},
]

function summary(role:string,r:Report) {
  const {extra,low_pv_kw,invitation:e}=r.inputs
  const risk=r.rounds[0].review
  const [a,b]=r.candidates
  const picked=r.candidates.find(c=>c.candidate_id===r.selected?.candidate_id)
  switch(role){
    case '预测': return [Object.keys(r.forecast.samples).length+' 景合成预测',
      r.inputs.normal_only?'仅正常样本':`低光伏 ${fmt(Math.max(...low_pv_kw))} kW · 增单 ${fmt(extra.demand_kwh)} kWh`]
    case '电网': return [`${e.request_kw} kW · ${e.can_reduce?'可减量':'须足额'}`,
      `基线 ${e.baseline_kw} kW · `+(e.can_reduce?`步长 ${e.step_kw} kW`:`预留 ${fmt(r.grid.reserved_kwh)} kWh`)]
    case '调度': return [a?r.candidates.map(c=>c.kw).join(' / ')+' kW 共用计划':'按原邀约试算',
      b?`按上限取整后再减 ${b.reduce_steps} 步`:a?'仅一档通过复核':'检查正常日订单与余光']
    case '风控': return [risk.veto?'驳回 '+e.request_kw+' kW'+(a?' · 已复核':''):a?'逐段复核通过':'未通过复核',
      !risk.complete?'缺少压力样本':risk.common.gap_kwh>0?`原案缺 ${fmt(risk.common.gap_kwh,5)} kWh`:
      `共同上限 ${fmt(risk.common.limit_kw,5)} kW`]
    default: return [r.decision?'已记录'+r.decision.action:picked?'已选 '+picked.kw+' kW':a?'提交人工选择':'不参与',
      a?r.candidates.length+' 档通过四景复核':'无可确认的共用计划']
  }
}

function Evidence({role,report:r}:{role:string; report:Report}) {
  const e=r.inputs.invitation
  const first=r.rounds[0]
  const {common}=first.review
  const selected=r.candidates.find(c=>c.candidate_id===r.selected?.candidate_id)
  if(!role)return null
  return <div className="da-evidence">
    {role==='预测'&&<>
      <p>期初 {fmt(r.forecast.initial_kwh)} kWh · 仅使用合成样本</p>
      {Object.entries(r.forecast.samples).map(([name,{scenario:s}])=>
        <p key={name}>{name} · 光伏峰值 {fmt(Math.max(...s.pv_kw))} kW · {s.orders.length} 单，
          合计 {fmt(s.orders.reduce((n,o)=>n+o.demand_kwh,0))} kWh</p>)}
    </>}
    {role==='电网'&&<>
      <p>基线 {e.baseline_kw} kW，每 15 分钟净削减 {e.request_kw} kW，
        共 {e.end-e.start} 段，需 {fmt(common.required_kwh,5)} kWh。</p>
      {e.reservations.map((v,i)=><p key={i}>{v.service} · {clock(v.start)}–{clock(v.end)}，
        预留 {v.kw} kW / {fmt(v.kwh,5)} kWh</p>)}
    </>}
    {role==='风控'&&Object.entries(first.review.cases).map(([name,c])=>
      <p key={name}>{name} · 可用 {fmt(c.available_kwh,5)} kWh · 持续上限 {fmt(c.limit_kw,5)} kW ·
        {c.feasible?'达标':'未达标'}</p>)}
    {role==='调度'&&<p>原邀约 {e.request_kw} kW · 四景共用上限 {first.review.complete?fmt(common.limit_kw,5)+' kW':'未核定'} ·
      已扣预留 {fmt(r.grid.reserved_kwh,5)} kWh</p>}
    {(role==='调度'||role==='总管')&&r.candidates.map(c=>
      <p key={c.candidate_id}>{c===selected?'已选 · ':''}{c.kw} kW · {c.reason} · {c.source}
        {c.reduce_steps>0&&` · 从最大档减 ${c.reduce_steps} × ${e.step_kw} kW`} · 余量 {fmt(c.margin_kwh,5)} kWh
        <br/><small>{c.candidate_id} · 摘要 {c.candidate_digest.slice(0,12)}</small></p>)}
    {role==='总管'&&<p>{r.decision?'已记录'+r.decision.action:r.reason}</p>}
  </div>
}

function Record({item:p,messages}:{item:Proposal;messages:Proposal[]}) {
  const {opinion:o}=p
  return <li>
    <b>{p.role}</b>
    <small>#{p.sequence} · 第 {p.version} 轮 · {o.source} {o.fallback}</small>
    <div>
      <p>{p.result}</p>
      <p className="da-opinion">{o.priority==='重点'?'重点 · ':''}{o.action} · {o.evidence} {fmt(o.value,5)}</p>
      <p><small>依据 · {p.basis}</small></p>
      <small>{p.parents.length?'上游 '+p.parents.map(i=>messages[i-1].role+' #'+i).join('、')+' → ':''}{p.output_ref}</small>
    </div>
  </li>
}

export default function Room({report:r,messages,inputs}:{report?:Report; messages:Proposal[]; inputs:Inputs}) {
  const [focus,show]=useState('')
  const dialog=useRef<HTMLDialogElement>(null)
  const failed=messages.find(p=>p.opinion.fallback)
  const last=messages.at(-1)
  const risk=r?.rounds[0].review
  const e=inputs.invitation
  function open(name:string){
    show(name)
    dialog.current?.showModal()
  }
  return <section className="da-room">
    <div className="da-line">
      <h2><GitBranch/>五角色协作</h2>
      <span className={'da-mode'+(failed?' da-warning':'')}>
        {failed?'已降级为规则 · '+failed.opinion.fallback:!inputs.model_requested?'本地规则 · 未调用模型':
          last?'模型 API 提案 · 程序裁决':'请求模型 API'}
      </span>
      <button className="text" onClick={()=>open('')}>协作记录 ({messages.length}) <ArrowRight/></button>
    </div>
    <div className="da-roles">
      {roles.map(({name,icon:Icon,next})=>{
        const role=messages.filter(p=>p.role===name).at(-1)
        const [action,basis]=r?summary(name,r):[role?.opinion.action||'等待提案',
          role?role.opinion.evidence+' '+fmt(role.opinion.value,5):'尚未收到结果']
        const target=name==='风控'&&(!risk?.veto||r?.rounds.length===1)?'总管':
          name==='总管'&&role?.output_ref==='rounds[1].kw'?'调度':next
        const source=role?.opinion.source==='模型 API'&&!role.opinion.offer?'模型评议':role?.opinion.source
        return <button key={name} className="panel da-role" aria-label={name+'依据'}
          onClick={()=>open(name)} disabled={!role}>
          <span className="da-person"><i><Icon/></i>{name}<small>{source||'待处理'}</small></span>
          <b>{action}</b><span>{basis}</span>
          <span className="da-to"><ArrowRight/>{target}<em>依据 ›</em></span>
        </button>
      })}
    </div>
    <div className="da-path" role="status">
      {r?<><span>{clock(e.start)}–{clock(e.end)} 邀约 {e.request_kw} kW</span>
        <ArrowRight/><b className={risk?.veto?'veto':''}>{risk?.veto?'风控驳回':'通过压力测试'}</b>
        {r.rounds.length>1&&<><ArrowRight/><span>{risk?.veto?'按反馈重算':'生成共用计划'} {r.rounds.slice(1).map(x=>x.kw).join(' / ')} kW</span></>}
        <ArrowRight/><b>{r.candidates.length?r.candidates.length+' 档四景复核通过':'无可选方案'}</b>
      </>:last?'#'+last.sequence+' '+last.role+' · '+last.result:'正在接收协作记录…'}
    </div>
    <dialog ref={dialog} className="da-trace">
      <div className="modal-head"><h2>{focus?focus+' · 详细依据':'协作记录'}</h2>
        <button aria-label="关闭" onClick={()=>dialog.current?.close()}><X/></button></div>
      {r&&<p>修订 {r.revision} · 方案 {r.plan_id.slice(0,8)} · 输入 {r.digest.slice(0,10)}<br/>
        {r.forecast.issued_at} · {r.grid.settlement}。{r.forecast.source}。</p>}
      {r&&<Evidence role={focus} report={r}/>}
      <ol>{messages.filter(p=>!focus||focus===p.role).map(p=>
        <Record item={p} messages={messages} key={p.sequence}/>)}</ol>
      {focus&&<button className="text" onClick={()=>show('')}>查看全部交接记录 <ArrowRight/></button>}
    </dialog>
  </section>
}
