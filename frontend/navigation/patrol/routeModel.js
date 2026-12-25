// The identifier, never proximity, decides whether a stop follows the library.
export function poseOf({x,y,yaw}){
  return {x,y,yaw:yaw??null}
}
export function fromStop(stop,catalog){
  const p=stop.temporary??catalog.get(stop.pointId)
  if(!p)return null
  return {...poseOf(p),pointId:stop.pointId,action:stop.action}
}
export function samePose(a,b){
  return !!a&&!!b&&a.x===b.x&&a.y===b.y&&(a.yaw===b.yaw||
    a.yaw!=null&&b.yaw!=null&&Math.abs(a.yaw-b.yaw)<1e-8)
}
export function asStop(place,catalog){
  const {pointId,action}=place
  if(pointId&&samePose(place,catalog.get(pointId)))return {pointId,action}
  return {temporary:poseOf(place),action}
}
export function matchesRoute(route,places,catalog){
  return !!route&&route.stops.length===places.length&&route.stops.every((s,i)=>{
    const p=places[i]
    return s.pointId===p.pointId&&s.action===p.action&&samePose(fromStop(s,catalog),p)
  })
}
