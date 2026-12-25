export const maxLoops = 8
export const actions = {arrive:'仅到达', wait:'停留 5 秒', snapshot:'地图快照'}

// Editor headings are degrees. Nav2 headings are radians or null for free arrival.
export function waypoint([x,y,heading]){
  const yaw=heading===null||heading===''?null:Number(heading)
  if(!Number.isFinite(x)||!Number.isFinite(y)||(yaw!==null&&!Number.isFinite(yaw)))
    throw Error('请输入有效坐标和朝向')
  return [x,y,yaw===null?null:yaw*Math.PI/180]
}

// Simulation reports the current loop and station. Onboard sends cumulative
// progress over a compact route, with a single optional return after all laps.
export function routeProgress(state){
  const completed=Number.isInteger(state.completed)?state.completed:0
  const loops=state.loops??1
  const home=state.returnHome?1:0
  const count=(state.waypoints?.length||0)-home
  const total=state.total??count*loops+home
  const loop=state.loop??(count>0?Math.min(1+Math.floor(completed/count),loops):1)
  const visited=Math.max(0,completed-(loop-1)*count)
  let active=-1
  if(state.phase!=='arrived'&&completed<total){
    if('waypoint_index' in state)active=state.waypoint_index??-1
    else if(['starting','running','paused','failed','interrupted'].includes(state.phase))active=visited
  }
  return {completed,total,loop,loops,visited,active}
}

// Update references, not coincident coordinates. Position and yaw can each
// have a local override in the current task. Both catalogs use degrees.
export function reconcilePoint(place,previous,current){
  const before=previous.get(place.pointId),after=current.get(place.pointId)
  if(!before||!after)return place
  const followPosition=place.x===before.x&&place.y===before.y
  const followYaw=place.yaw===before.yaw||(place.yaw!=null&&before.yaw!=null&&Math.abs(place.yaw-before.yaw)<1e-9)
  const x=followPosition?after.x:place.x,y=followPosition?after.y:place.y
  const yaw=followYaw?after.yaw:place.yaw
  return x===place.x&&y===place.y&&yaw===place.yaw?place:{...place,x,y,yaw}
}
