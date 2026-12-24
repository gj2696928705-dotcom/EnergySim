import type { Inputs, Key, Proposal, Report } from './types'

export class InvalidInputs extends Error {}

// The local POST stream emits one JSON data line per SSE message. A read can
// contain several messages or split in the middle of a UTF-8 code point.
export async function streamRun(key:Key, inputs:Inputs, started:(key:Key)=>void,
                                progress:(p:Proposal)=>void):Promise<Report> {
  const response=await fetch('/api/day-ahead/stream',{
    method:'POST',headers:{'Content-Type':'application/json',Accept:'text/event-stream'},
    body:JSON.stringify({...key,inputs}),
  })
  if(response.status===422) throw new InvalidInputs((await response.json()).detail)
  if(!response.ok) throw Error((await response.json()).detail || '计算请求失败')
  if(!response.body) throw Error('未收到协作记录')
  const reader=response.body.pipeThrough(new TextDecoderStream()).getReader()
  let pending=''
  try {
    while(true){
      const {value,done}=await reader.read()
      if(done) throw Error('协作流已中断，请重新计算')
      const blocks=(pending+value).split('\n\n')
      pending=blocks.pop()!
      for(const block of blocks){
        const [event,data]=block.split('\n')
        const payload=JSON.parse(data.slice(6))
        switch(event){
          case 'event: started': started({...key,revision:payload.revision}); break
          case 'event: proposal': progress(payload); break
          case 'event: report': return payload
          default: throw Error('计算期间输入已变更，方案已失效')
        }
      }
    }
  } finally {
    await reader.cancel()
  }
}
