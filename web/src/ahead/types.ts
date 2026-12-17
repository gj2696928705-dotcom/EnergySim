import type { Metrics, Order, Plan, Scenario } from '../model'

export type Window = {start:number; end:number}
export type Reserve = Window & {service:'调峰'|'调频'; kw:number; kwh:number}
export type Event = Window & {
  request_kw:number; step_kw:number; can_reduce:boolean; baseline_kw:number; reservations:Reserve[]
}
export type Inputs = {
  invitation:Event; site:Scenario; low_pv_kw:number[]; extra:Order; normal_only:boolean; model_requested:boolean
}
export type Exposure = {
  surplus_kwh:number; available_kwh:number; required_kwh:number; gap_kwh:number
  power_limit_kw:number; limit_kw:number; feasible:boolean; reason:string
}
export type Round = {
  version:number; scope:'normal'|'common'; kw:number; plans:Record<string,Plan>; error:string
  review:{cases:Record<string,Exposure>; common:Exposure; complete:boolean; veto:string}
  audit:{passed:boolean; detail:string; metrics:Record<string,Metrics>}
}
export type Proposal = {
  sequence:number; version:number; parents:number[]; basis:string; role:string; result:string
  previous_veto:string; output_ref:string
  opinion:{source:string; action:string; evidence:string; value:number; priority:string; fallback:string}
}
export type Report = {
  revision:number; digest:string; plan_id:string; inputs:Inputs
  grid:{reserved_kw:number[]; reserved_kwh:number; settlement:string}
  forecast:{issued_at:string; target_day:string; source:string; initial_kwh:number
            samples:Record<string,{scenario:Scenario}>}
  rounds:Round[]; proposals:Proposal[]; recommended_kw:number|null; reason:string; residual_risk:string
}
export type Key = {session:string; revision:number}
export type Action = '确认'|'退回'|'拒绝'
export type Entry = {report:Report; decision?:{action:Action; recorded_at:string}}
