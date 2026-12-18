import { Check, GitBranch, ShieldCheck } from 'lucide-react'
import { clock, fmt } from '../model'
import Replay from './Replay'
import type { Action, Entry, Report } from './types'

function Risk({report:r}:{report:Report}) {
  const first=r.rounds[0], review=first.review, common=review.common
  const scale=Math.max(first.kw,...Object.values(review.cases).map(x=>x.limit_kw))
  return <section className="da-risk panel">
    <div className="da-line">
      <h2><ShieldCheck/>原邀约压力测试</h2>
      <small>每景需 {fmt(common.required_kwh,4)} kWh · 虚线为邀约 {first.kw} kW</small>
    </div>
    <div className="table"><table>
      <thead><tr><th>情景</th><th>余光 kWh</th><th>可用 kWh</th><th>缺口 kWh</th>
        <th>持续上限 kW</th><th>原邀约</th></tr></thead>
      <tbody>{Object.entries(review.cases).map(([name,x])=>
        <tr key={name} className={x.feasible?'':'da-fail'}>
          <td>{name}</td><td>{fmt(x.surplus_kwh,4)}</td><td>{fmt(x.available_kwh,4)}</td>
          <td>{fmt(x.gap_kwh,4)}</td>
          <td><div className="da-bar"><div><i style={{width:x.limit_kw/scale*100+'%'}}/>
            <b style={{left:first.kw/scale*100+'%'}}/></div>{fmt(x.limit_kw,5)}</div></td>
          <td><span>{x.feasible?'可行':'驳回'}</span></td>
        </tr>)}</tbody>
    </table></div>
    <p>{review.veto||'各样本的功率与电量均满足原邀约。'} {first.error}</p>
  </section>
}

function Trace({report:r}:{report:Report}) {
  const failed=r.proposals.find(p=>p.opinion.fallback)
  return <section className="panel da-trace">
    <div className="da-line"><h2><GitBranch/>五角色协作</h2>
      <small>修订 {r.revision} · 方案 {r.plan_id.slice(0,8)} · 输入 {r.digest.slice(0,10)}</small></div>
    <div className={'da-mode'+(failed?' da-warning':'')}>
      {failed?'已降级为规则 · '+failed.opinion.fallback:r.inputs.model_requested?
        '模型 API 评议 · 程序裁决':'本地规则 · 未调用模型'}
    </div>
    <ol>{r.proposals.map(p=><li key={p.sequence}>
      <b>{p.role}</b><small>第 {p.version} 轮 · {p.opinion.source} · #{p.sequence} {p.parents.length>0&&'← '+p.parents.join(' / ')}</small>
      <div><p>{p.result}</p>
        <p className="da-opinion">{p.opinion.priority==='重点'?'重点 · ':''}{p.opinion.action} · {p.opinion.evidence} {fmt(p.opinion.value,5)}</p>
        <small>{p.basis}</small></div>
    </li>)}</ol>
    <p>{r.forecast.issued_at} · {r.grid.settlement}。{r.forecast.source}。</p>
  </section>
}

export default function Review({entry,active,busy,decide,dark}:{
  entry:Entry; active:boolean; busy:boolean; decide:(a:Action)=>void; dark:boolean
}) {
  const {report:r,decision}=entry
  const [first,second]=r.rounds
  const e=r.inputs.invitation
  const ok=r.recommended_kw!==null && second?.scope==='common' && second.audit.passed &&
    second.review.complete && !second.review.veto && Object.keys(second.plans).length===4
  const limit=first.review.common.limit_kw
  const margin=second&&second.review.common.available_kwh-second.review.common.required_kwh
  return <>
    <div className="da-results">
    <section className={'panel da-decision'+(ok?'':' da-no')}>
      <div className="da-line">
        <span>{r.forecast.target_day} · 北京时间 {clock(e.start)}–{clock(e.end)} · 基线 {e.baseline_kw} kW</span>
        <span>修订 {r.revision} · {active?'本次计算':'历史快照'}</span>
      </div>
      <div className="da-kpis">
        <div><small>正常提案 · {first.audit.passed?'复核通过':'未通过'}</small><strong>{first.kw} kW</strong></div>
        <div><small>共用持续上限</small><strong>{first.review.complete?fmt(limit,5)+' kW':'缺景'}</strong></div>
        <div><small>{ok?'四景共用建议':'总管结论'}</small>
          <strong>{ok?r.recommended_kw+' kW':'不参与'}</strong></div>
      </div>
      <p>{ok&&decision?'四景共用计划逐段通过':r.reason}{ok&&' · 剩余电量裕度 '+fmt(margin,5)+' kWh'}</p>
      <p>{r.residual_risk}</p>
      <div className="da-actions">
        {decision?<b><Check/>已记录{decision.action} · {new Date(decision.recorded_at).toLocaleTimeString()}</b>:
          active?<>{ok&&<button className="primary" disabled={busy} onClick={()=>decide('确认')}>
            <Check/>确认建议</button>}
            <button className="outline" disabled={busy} onClick={()=>decide('退回')}>退回</button>
            <button className="outline" disabled={busy} onClick={()=>decide('拒绝')}>拒绝</button>
          </>:<b>旧方案已失效</b>}
        <small>仅在本次会话记录决定，不申报、不执行</small>
      </div>
    </section>
    <Replay report={r} dark={dark}/>
    <Risk report={r}/>
    </div>
    <Trace report={r}/>
  </>
}
