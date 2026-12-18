import { useEffect, useRef, useState } from 'react'
import { ArrowLeft, Download, Moon, RotateCcw, Sun, Zap } from 'lucide-react'
import { api, saveJson } from '../model'
import Controls from './Controls'
import Review from './Review'
import type { Action, Entry, Inputs, Key, Report } from './types'
import './day-ahead.css'

const endpoint='day-ahead/'
const preference='energysim.ahead.theme'

export default function DayAhead(){
  const [initial,setInitial]=useState<Inputs>()
  const [draft,setDraft]=useState<Inputs>()
  const [history,setHistory]=useState<Entry[]>([])
  const [index,select]=useState(0)
  const [busy,setBusy]=useState(true)
  const [error,setError]=useState('')
  const [dirty,setDirty]=useState(false)
  const [dark,setDark]=useState(()=>{
    try{return localStorage.getItem(preference)==='dark'}catch{return false}
  })
  function toggleTheme(){
    setDark(!dark)
    try{localStorage.setItem(preference,dark?'light':'dark')}catch{/* Private session. */}
  }
  const session=useRef<Promise<Key>|undefined>(undefined)
  const entry=history[index]
  const active=index===0&&!dirty
  const fail=(e:unknown)=>setError(String(e).replace('Error: ',''))

  async function run(input:Inputs) {
    setBusy(true);setError('');setDirty(true)
    try{
      const key=await session.current!
      const report=await api<Report>(endpoint+'run',{...key,inputs:input})
      session.current=Promise.resolve({...key,revision:report.revision})
      setHistory(old=>[{report},...old].slice(0,20));select(0);setDirty(false)
    }catch(e){fail(e)}
    finally{setBusy(false)}
  }
  useEffect(()=>{
    document.title='日前协作 · EnergySim'
    session.current=api<Key>(endpoint+'sessions',{})
    Promise.all([api<Inputs>(endpoint+'example'),session.current]).then(([input])=>{
      setInitial(input);setDraft(input);void run(input)
    }).catch(e=>{fail(e);setBusy(false)})
  },[])

  function edit(input:Inputs){
    setDraft(input);setDirty(true);setError('')
    // Invalidate immediately, including edits undone before the next solve.
    session.current=session.current!.then(key=>api<Key>(endpoint+'revise',key))
    void session.current.catch(fail)
  }
  async function decide(action:Action){
    if(!active||!entry||busy)return
    setBusy(true);setError('')
    try{
      const {plan_id,digest,revision}=entry.report
      const {session:id}=await session.current!
      const {recorded_at}=await api<{recorded_at:string}>(endpoint+'decide',
        {session:id,revision,digest,plan_id,action})
      setHistory(([current,...older])=>[{...current,decision:{action,recorded_at}},...older])
    }catch(e){setDirty(true);fail(e)}
    finally{setBusy(false)}
  }
  return <div className="ahead-shell" data-theme={dark?'dark':'light'}>
    <header><div className="wrap header">
      <div className="brand"><span><Zap/></span>EnergySim</div>
      <a className="da-link" href="/"><ArrowLeft/>策略对比</a>
      <span className="local"><i/>本地仿真</span>
      <button type="button" className="text" aria-label="切换主题" aria-pressed={dark}
        onClick={toggleTheme}>{dark?<Sun/>:<Moon/>}{dark?'浅色':'深色'}</button>
    </div></header>
    <main className="wrap da">
      <div className="toolbar">
        <div><h1>办公园区 · 日前协作</h1>
          <p>合成预测 · 规则调度 · 仅核算响应能力与购电费</p></div>
        <div className="tools">
          <button className="text" disabled={!initial||busy} onClick={()=>initial&&edit(initial)}><RotateCcw/>恢复默认</button>
          <select aria-label="方案历史" disabled={!history.length||busy} value={index} onChange={e=>select(+e.target.value)}>
            {history.map(({report:r,decision},i)=>
              <option value={i} key={r.plan_id}>{i===0&&!dirty?'当前':'历史'} · 修订 {r.revision}
                {decision?' · 已'+decision.action:''}</option>)}
          </select>
          <button className="outline" disabled={!entry||busy} onClick={()=>
            saveJson(entry.report,'day-ahead-'+entry.report.plan_id)}><Download/>导出复核 JSON</button>
        </div>
      </div>
      {error&&<div role="alert" className="notice error">{error}</div>}
      {!active&&entry&&<div className="notice" role="status">
        {dirty?'输入已变更，旧方案已失效。请重新协作计算。':'正在查看历史记录，编辑区仍为当前输入。'}回放和导出使用所选快照。
      </div>}
      <div className="da-layout">
        {draft&&<Controls value={draft} update={edit} busy={busy} run={()=>run(draft)}/>}
        <div className="content">
          {entry?<Review key={entry.report.plan_id} entry={entry} active={active} busy={busy} decide={decide} dark={dark}/>:
            busy&&<p>正在核算日前能力…</p>}
        </div>
      </div>
      <footer>单站单日 · 96 段功率 / 97 个电量边界 · 含开始不含结束 · 本页保留最近 20 次计算，刷新清空</footer>
    </main>
  </div>
}
