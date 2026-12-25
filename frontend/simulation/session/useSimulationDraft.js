import {waypoint,reconcilePoint} from '../../navigation/patrol/patrol.js'
import {computed,shallowReactive} from 'vue'

const degrees=a=>Math.abs(a)<=Math.PI?a*180/Math.PI:Math.atan2(Math.sin(a),Math.cos(a))*180/Math.PI
export const deg=a=>Math.round(degrees(a))
const defaults=({selected,preset})=>({selected,preset,patrol:false,stops:[],loops:1,route:null})

// The executor reports a solved heading even when the requested heading was free.
function requested(pose,automatic){
  return pose&&automatic?[pose[0],pose[1],null]:pose
}
export const singleGoal=s=>requested(s.goal,s.auto_yaw?.[0])
const same=(a,b)=>b&&a.every((v,i)=>v===b[i]||v!=null&&b[i]!=null&&Math.abs(v-b[i])<1e-5)

// The editor keeps radians and optional point IDs. Only numeric poses go to Nav2.
function pose([x,y,a]){
  return {x,y,yaw:a===null?null:degrees(a)}
}
export function fromPlace({x,y,yaw,pointId,action}){
  const target=waypoint([x,y,yaw])
  if(pointId)target.pointId=pointId
  if(action)target.action=action
  return target
}

export function useSimulationDraft(initial,saved){
  const edit=shallowReactive({...defaults(initial),...saved})
  const targets=computed(()=>edit.patrol?edit.stops:[edit.selected])
  const total=computed(()=>edit.patrol?edit.stops.length*edit.loops:1)
  const places=computed(()=>targets.value.map(target=>{
    const [x,y,a]=target
    return {x,y,yaw:a===null?null:degrees(a),action:target.action??'dwell',pointId:target.pointId}
  }))

  function syncDrafts(previous,current){
    function sync(target){
      if(!target?.pointId)return target
      const p={...pose(target),pointId:target.pointId,action:target.action}
      const next=reconcilePoint(p,previous,current)
      return next===p?target:fromPlace(next)
    }
    edit.selected=sync(edit.selected)
    const stops=edit.stops.map(sync)
    if(stops.some((stop,i)=>stop!==edit.stops[i]))edit.stops=stops
  }
  function reset(scene){
    const custom=!!edit.stops.length||edit.preset==='custom'
    Object.assign(edit,defaults(scene))
    return custom
  }
  function select(goal){
    edit.selected=goal
    edit.preset='custom'
  }
  function restoreTask(s){
    edit.route=null
    edit.patrol=!!s.waypoints?.length
    edit.loops=s.loops||1
    if(edit.patrol)edit.stops=s.waypoints.map((p,i)=>requested(p,s.auto_yaw?.[i]).slice())
    else if(s.goal)select(singleGoal(s).slice())
  }
  function matchesTask(s){
    if(s.scanPlanner&&s.goal)return true
    if(!edit.patrol)return !s.waypoints?.length&&same(edit.selected,singleGoal(s))
    return (s.loops||1)===edit.loops&&edit.stops.length>=2&&edit.stops.length===s.waypoints?.length&&
      edit.stops.every((p,i)=>(p[2]===null)===!!s.auto_yaw?.[i]&&same(p[2]===null?p.slice(0,2):p,s.waypoints[i]))
  }
  function planTarget(){
    return edit.patrol?{waypoints:edit.stops.map(pose),loops:edit.loops}:pose(edit.selected)
  }
  return {edit,targets,total,places,syncDrafts,reset,select,restoreTask,matchesTask,planTarget}
}
