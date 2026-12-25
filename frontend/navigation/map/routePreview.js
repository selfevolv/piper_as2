import {computed,ref,shallowRef,watch} from 'vue'
import {sensorRequest} from '../../app/workspace.js'

export function useRoutePreview(props,stops){
  const paths=shallowRef([]),status=ref(''),retry=ref(0)
  const scope=computed(()=>{
    const s=props.state
    return !props.locked&&s?.available&&s.pathPreview&&s.mapId
      ?JSON.stringify([s.epoch,s.runtimeId,s.mapId,props.grid.version]):null
  })
  // Serialize requests to the shared Nav2 action server. Reuse an in-flight
  // segment when another station is appended before its result arrives.
  let pending=Promise.resolve(),cache=new Map(),initialYaw
  watch([scope,stops,retry],async([id,points,attempt],[previous,,lastAttempt],cleanup)=>{
    let stale=false
    cleanup(()=>{stale=true})
    paths.value=[]
    status.value=''
    if(!id||points.length<2||id!==previous||attempt!==lastAttempt){
      cache=new Map()
      initialYaw=props.pose?.[2]
    }
    if(props.locked||points.length<2)return
    if(!id)return
    const mapId=props.state.mapId
    const current=cache,used=new Map(),errors=[]
    let yaw=initialYaw
    for(let i=1;i<points.length;i++){
      const from=points[i-1],goal=points[i]
      if(!from||!goal){
        yaw=initialYaw
        continue
      }
      const start=[from[0],from[1],from[2]??yaw]
      const key=JSON.stringify([start,goal])
      let result=current.get(key)
      if(!result){
        status.value='正在规划 '+i+' → '+(i+1)
        await pending
        if(stale)return
        result=current.get(key)
        if(!result){
          pending=sensorRequest('/api/navigation/preview',{mapId,start,goal})
            .catch(e=>({error:e.message}))
          result=await pending
          current.set(key,result)
          if(stale)return
        }
      }
      used.set(key,result)
      if(result.path?.length){
        paths.value=[...paths.value,result.path]
        yaw=result.yaw
      }else{
        errors.push(i+' → '+(i+1)+' '+(result.error||'无路径'))
        yaw=initialYaw
      }
    }
    cache=used
    status.value=errors.join(' · ')
  },{immediate:true})
  return {paths,status,replan:()=>retry.value++}
}
