import {computed,ref,shallowRef,watch} from 'vue'
import {sensorRequest} from '../../app/workspace.js'

// Snapshot transfers can span several navigation reports. Keep displaying
// the completed snapshot in the current odom session while the next one loads.
export function useAccumulatedCloud(source){
 const view=computed(source)
 const frame=shallowRef(null),failure=ref('')
 let pending=false
 watch(view,async current=>{
  const {accumulation:id,odomSession:session}=current||{}
  if(session!==frame.value?.session)frame.value=null
  if(!session||!id){frame.value=null;failure.value='';return}
  if(pending||id===frame.value?.id)return
  pending=true
  const requested=performance.now()
  try{
   const snapshot=await sensorRequest('/api/navigation/accumulated?id='+encodeURIComponent(id))
   if(!view.value?.accumulation||view.value.odomSession!==session||snapshot.session!==session)return
   if(typeof snapshot.data!=='string'||!Number.isFinite(snapshot.age)||
      !Array.isArray(snapshot.origin)||snapshot.origin.length!==3||!snapshot.origin.every(Number.isFinite))throw Error()
   frame.value={...snapshot,id,sampled:requested-1000*snapshot.age}
   failure.value=''
  }catch{
   if(view.value?.odomSession===session)failure.value='累计点云读取失败'
  }finally{pending=false}
 },{immediate:true})
 const cloud=computed(()=>{
  const {odomSession,odomToBase}=view.value||{}
  if(!view.value?.accumulation||!frame.value||frame.value.session!==odomSession||!Array.isArray(odomToBase)||
     odomToBase.length!==4||!odomToBase.every(Number.isFinite))return null
  return {...frame.value,odomToBase}
 })
 const status=computed(()=>view.value?.accumulationError||failure.value||
  (frame.value&&!cloud.value?'等待里程计位姿':view.value?.accumulation?'正在读取累计点云':'暂无累计点云'))
 return {cloud,status}
}
