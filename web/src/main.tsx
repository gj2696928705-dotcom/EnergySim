import { useEffect, useRef, useState } from 'react'
import { createRoot } from 'react-dom/client'
import { AlertCircle, ArrowLeftRight, Check, ChevronDown, Download, FileJson, FileSpreadsheet,
  GitFork, LoaderCircle, Pause, Play, RotateCcw, StepForward, Sun, Upload, X, Zap } from 'lucide-react'
import { api, clock, detailHeader, detailRows, fmt, keys, labels, money, saveCsv, saveJson, states, summary, tariff } from './model'
import type { Key, Run, Scenario } from './model'
import Editor from './Editor'
import Flow from './Flow'
import Chart from './Chart'
import Summary from './Summary'
import './style.css'
import DayAhead from './ahead/DayAhead'

function App(){
  const [draft,setDraft]=useState<Scenario>()
  const [initial,setInitial]=useState<Scenario>()
  const [origin,setOrigin]=useState('内置示例 · 合成')
  const [run,setRun]=useState<Run>()
  const [error,setError]=useState('')
  const [busy,setBusy]=useState(true)
  const [active,setActive]=useState<Key>('C')
  const [t,setTime]=useState(48)
  const [playing,setPlaying]=useState(false)
  const [dialog,setDialog]=useState<'detail'|'summary'|'export'|null>(null)
  const file=useRef<HTMLInputElement>(null)
  const modal=useRef<HTMLDialogElement>(null)
  const dirty=JSON.stringify(draft)!==JSON.stringify(run?.scenario)
  const s=run?.scenario, result=run?.results[active], p=result?.plan
  const exportId=run?.fingerprint.slice(0,10)??''
  const rows=run && dialog==='detail'?[detailHeader(run.scenario),...detailRows(run,active)]:
    run && dialog==='summary'?summary(run):[]

  async function calculate(input?:Scenario){
    setBusy(true);setError('');setPlaying(false)
    try{
      const data=input??await api<Scenario>('example')
      if(!input){setInitial(data);setDraft(data)}
      const next=await api<Run>('compare',data)
      setRun(next)
      setActive(k=>next.results[k].plan?k:keys.find(x=>next.results[x].plan)??k)
    }catch(e){setError(String(e).replace('Error: ',''))}
    finally{setBusy(false)}
  }
  useEffect(()=>{void calculate()},[])
  useEffect(()=>{
    if (!playing) return
    if (t===95){setPlaying(false);return}
    const id=setTimeout(()=>setTime(t+1),650)
    return ()=>clearTimeout(id)
  },[t,playing])
  useEffect(()=>{if(dialog){setPlaying(false);modal.current?.showModal()}},[dialog])
  function edit(s:Scenario,source='已编辑'){
    setDraft(s);setOrigin(source);setPlaying(false);setError('')
  }
  function seek(slot:number){setTime(slot);setPlaying(false)}
  function choose(k:Key){setActive(k);setPlaying(false)}
  async function load(file:File){
    setBusy(true);setError('');setPlaying(false)
    try{
      const data=JSON.parse(await file.text())
      edit(await api<Scenario>('validate',data),'导入场景')
    }catch(e){setError('导入失败，原场景已保留。'+String(e))}
    finally{setBusy(false)}
  }
  return <>
    <header><div className="wrap header">
      <div className="brand"><span><Zap/></span>EnergySim</div>
      <span className="product">光储充微电网仿真与智能调度平台</span>
      <a className="da-link" href="/?view=day-ahead">日前协作</a>
      <span className="local"><i/>本地仿真</span>
      <button className="outline" disabled={!run} onClick={()=>setDialog('export')}><Download/>导出结果<ChevronDown/></button>
    </div></header>
    <main className="wrap">
      <div className="toolbar">
        <div className="title"><Sun/><h1>{draft?.name??'场景加载中'}</h1><span>{origin}</span></div>
        <div className="tools">
          <input type="file" ref={file} accept=".json" hidden onChange={e=>{
            const f=e.target.files?.[0];if(f)void load(f);e.target.value=''
          }}/>
          <button className="text" disabled={busy||!initial} onClick={()=>initial&&edit(initial,'内置示例 · 合成')}><RotateCcw/>恢复默认</button>
          <button className="outline" disabled={busy} onClick={()=>file.current?.click()}><Upload/>导入场景</button>
          <button className="primary" disabled={busy} onClick={()=>calculate(draft)}>
            {busy?<LoaderCircle className="spin"/>:<ArrowLeftRight/>}{busy?'计算中':'对比策略'}</button>
        </div>
      </div>
      {error && <div className="notice error" role="alert"><AlertCircle/>{error}</div>}
      {run && dirty && <div className="notice" role="status"><AlertCircle/>场景已变更。回放、对比和导出仍使用上次计算快照，请点击“对比策略”重新计算。</div>}
      {draft && <div className="layout">
        <Editor s={draft} update={edit}/>
        {run && s && result ? <div className="content">
          <div className="overview">
            <section className="panel replay">
              <div className="heading"><h2><GitFork/>能量流</h2>
                <div className="tabs">{keys.map(k=>
                  <button key={k} aria-pressed={active===k} onClick={()=>choose(k)}>{k} {labels[k]}</button>)}</div></div>
              {p ? <>
                <div className="timestamp"><strong>{clock(t)}</strong>
                  <span>– {clock(t+1)}</span><span>电价 {tariff(s.price[t])} 元/kWh</span></div>
                <Flow s={s} p={p} t={t}/>
                <div className="controls">
                  <button className="play" aria-label={playing?'暂停':'播放'} onClick={()=>{
                    if(t===95)setTime(0);setPlaying(!playing)
                  }}>{playing?<Pause/>:<Play/>}</button>
                  <button className="icon" title="前进 15 分钟" aria-label="单步" disabled={t===95}
                    onClick={()=>seek(t+1)}><StepForward/></button>
                  <button className="icon" title="重置时刻" aria-label="重置时刻" onClick={()=>seek(0)}><RotateCcw/></button>
                  <div className="range"><input aria-label="仿真时刻" type="range" min={0} max={95} value={t}
                    style={{background:'linear-gradient(to right,#078779 '+t/95*100+'%,#dae5e9 0)'}}
                    onChange={e=>seek(+e.target.value)}/>
                    <div><span>00:00</span><span>06:00</span><span>12:00</span><span>18:00</span><span>23:45</span></div>
                  </div>
                </div>
              </>:<div className="empty"><AlertCircle/><h3>{states[result.status]}</h3><p>{result.message}</p></div>}
            </section>
            <Summary run={run} active={active} choose={choose} t={t} show={()=>setDialog('summary')}/>
          </div>
          {p && <Chart s={s} p={p} t={t} seek={seek} details={()=>setDialog('detail')}/>}
        </div>:<div className="empty">{busy?'正在计算全天调度…':'暂无计算结果'}</div>}
      </div>}
      <footer><span>单站离线仿真 · 96 × 15 分钟 · 仅计分时购电费</span>
        {run && <span title={run.fingerprint}>v{run.version} · 场景指纹 {exportId}</span>}</footer>
    </main>
    <dialog ref={modal} onClose={()=>setDialog(null)}>
      {dialog && run && <><div className="modal-head"><h2>{dialog==='export'?'导出计算快照':
        dialog==='summary'?'全天策略汇总':active+' '+labels[active]+' · 逐时明细'}</h2>
        <button className="icon" aria-label="关闭" onClick={()=>modal.current?.close()}><X/></button></div>
        <div className="snapshot"><Check/>{run.scenario.name} · {exportId} {dirty?'（上次计算）':''}</div>
        {dialog==='export'?<div className="exports">
          <button onClick={()=>saveJson(run.scenario,exportId+'-scenario')}><FileJson/>场景 JSON<Download/></button>
          <button disabled={!keys.some(k=>run.results[k].plan)} onClick={()=>saveCsv(
            [detailHeader(run.scenario),...keys.flatMap(k=>detailRows(run,k))],exportId+'-slots'
          )}><FileSpreadsheet/>逐时结果 CSV（可行方案）<Download/></button>
          <button onClick={()=>saveCsv(summary(run),exportId+'-summary')}><FileSpreadsheet/>策略汇总 CSV<Download/></button>
          <button onClick={()=>saveJson(run,exportId+'-run')}><FileJson/>完整结果 JSON<Download/></button>
        </div>:<div className="table"><table><thead><tr>{rows[0].slice(0,dialog==='summary'?-3:-1)
          .map((v,i)=><th key={i}>{v}</th>)}</tr></thead><tbody>
          {rows.slice(1).map((row,i)=><tr key={i} className={dialog==='detail'&&i===t?'selected':''}
            onClick={()=>{if(dialog==='detail'){seek(i);modal.current?.close()}}}>
            {row.slice(0,dialog==='summary'?-3:-1).map((v,j)=>{
              const heading=String(rows[0][j])
              const shown=typeof v!=='number'?v??'—':heading.startsWith('电价')?tariff(v):
                heading.endsWith('(元)')?money(v):fmt(v,4)
              return <td key={j}>{shown}</td>
            })}
          </tr>)}</tbody></table></div>}
      </>}
    </dialog>
  </>
}

const ahead=new URLSearchParams(location.search).get('view')==='day-ahead'
createRoot(document.getElementById('root')!).render(ahead?<DayAhead/>:<App/>)
