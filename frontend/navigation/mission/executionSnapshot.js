// Only copy execution data. A saved point, a route draft and the active task
// can subsequently change independently, even when stations share a pose.
export function captureExecution(binding,route,places,loops,catalog){
  const names=new Map(catalog.map(p=>[p.id,p.name]))
  const stations=places.map(({x,y,yaw,pointId,action})=>Object.freeze({
    x,y,yaw,pointId,action,name:pointId?names.get(pointId):undefined
  }))
  return Object.freeze({
    binding:binding&&Object.freeze({...binding}),
    route:route?Object.freeze({id:route.id,name:route.name}):null,
    stations:Object.freeze(stations),loops,total:stations.length*loops
  })
}

// The wire protocol has no catalog IDs. Verify the submitted order before
// displaying local labels. An unrelated task only has executor coordinates.
export function matchesExecution(snapshot,state,simulation=false){
  if(!snapshot?.binding||state.kind==='return'||state.scanPlanner)return false
  const {binding,stations,loops}=snapshot
  if(simulation){
    if(state.mapId!==binding.version)return false
  }else{
    if(state.mapId!==binding.id)return false
    const version=state.version??state.mapVersion
    if(version&&version!==binding.version)return false
  }
  const points=state.waypoints?.length?state.waypoints:simulation&&state.goal?[state.goal]:[]
  if(points.length!==stations.length+Number(!!state.returnHome)||(state.loops||1)!==loops)return false
  return stations.every(({x,y,yaw},i)=>{
    const point=points[i]
    if(!point||point[0]!==x||point[1]!==y)return false
    if(point[2]==null||state.auto_yaw?.[i])return yaw==null
    return yaw!=null&&Math.abs(point[2]-yaw*Math.PI/180)<1e-9
  })
}
