import { useState } from 'react'
import { Check, Circle, CircleCheck, ShieldCheck } from 'lucide-react'
import { clock, fmt } from '../model'
import Replay from './Replay'
import Room from './Room'
import type { Action, Candidate, Report } from './types'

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

export default function Review({report:r,active,busy,record,dark}:{
  report:Report; active:boolean; busy:boolean; record:(a:Action|Candidate)=>void; dark:boolean
}) {
  const [original,preview]=useState(false)
  const {decision,candidates,selected}=r
  const first=r.rounds[0]
  const picked=candidates.find(c=>c.candidate_id===selected?.candidate_id)
  const current=picked||candidates[0]
  const row=current?r.rounds[current.version-1]:first
  const e=r.inputs.invitation
  const locked=busy||!active||!!decision
  return <>
    <Room report={r} inputs={r.inputs} messages={r.proposals}/>
    <div className="da-results">
      <section className={'panel da-decision'+(current?'':' da-no')}>
        <div className="da-line">
          <span>{r.forecast.target_day} · 北京时间 {clock(e.start)}–{clock(e.end)} · 基线 {e.baseline_kw} kW</span>
          <span>{active?'本次计算':'历史快照'} · 修订 {r.revision} · 输入 {r.digest.slice(0,10)}</span>
        </div>
        <div className="da-selection">
          <div className="da-kpis">
            <div><small>原邀约</small><strong>{first.kw} kW</strong></div>
            <div><small>四景共用上限</small><strong>{first.review.complete?fmt(first.review.common.limit_kw,5)+' kW':'缺景'}</strong></div>
            <div><small>{picked?'人工已选':current?'预览最大档':'总管结论'}</small>
              <strong>{current?current.kw+' kW':'不参与'}</strong></div>
          </div>
          {current?<div className="da-candidates">
            {candidates.map(c=>{
              const chosen=picked===c
              return <button key={c.candidate_id} disabled={locked} aria-pressed={chosen}
                onClick={()=>{preview(false);if(!chosen)record(c)}}>
                <span>{chosen?<CircleCheck/>:<Circle/>}{c.reduce_steps?'稳健备选':'最大响应'} · {c.kw} kW</span>
                <b>余量 {fmt(c.margin_kwh,5)} kWh</b>
                <small>{c.source} · {c.candidate_digest.slice(0,8)}</small>
              </button>
            })}
          </div>:<p>{r.reason}</p>}
        </div>
        {current&&<p className="da-proof">
          {candidates.length===1?'仅一档可选。':`${candidates[1].fallback?'模型降级，按本地规则':candidates[1].source}从最大档减 ${candidates[1].reduce_steps} 步 × ${e.step_kw} kW，${candidates[1].reason}。`}
          当前 {current.kw} kW 需 {fmt(row.review.common.required_kwh,5)} kWh，四景共用同一储能计划。
        </p>}
        <div className="da-actions">
          {decision?<b><Check/>已记录{decision.action} {picked&&picked.kw+' kW'} · {new Date(decision.recorded_at).toLocaleTimeString()}</b>:
            active?<>{current&&<button className="primary" disabled={busy||!picked||original} onClick={()=>record('确认')}>
              <Check/>{original?'请返回共用计划':picked?'确认所选 '+picked.kw+' kW':'请先选择方案'}</button>}
              <button className="outline" disabled={busy} onClick={()=>record('退回')}>退回</button>
              <button className="outline" disabled={busy} onClick={()=>record('拒绝')}>拒绝</button>
            </>:<b>旧方案已失效</b>}
          <small>仅在本机会话记录决定，不申报、不执行</small>
        </div>
      </section>
      {row.audit.passed&&<Replay report={r} dark={dark} current={row} original={original} preview={preview}/>}
      <Risk report={r}/>
      <small>{r.residual_risk} {r.grid.settlement}。</small>
    </div>
  </>
}
