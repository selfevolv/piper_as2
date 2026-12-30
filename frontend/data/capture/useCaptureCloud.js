import {computed,ref,shallowRef,watch} from 'vue'
import {useDocumentVisibility} from '@vueuse/core'
import {voxelGrid,cellSize} from '../../shared/renderers/sceneVoxels.js'
import {mapCloud,previewFrame} from '../../perception/cloud/pcd'

export function useCaptureCloud(device,task,panes,staticMap){
  const visibility=useDocumentVisibility()
  const live=shallowRef(null),saved=shallowRef(null)
  const message=ref(''),resultMessage=ref(''),retry=ref(0)
  const resultId=computed(()=>!task.value.rgb&&task.value.phase==='synced'&&task.value.id||'')
  const history=shallowRef(null)
  const grid=voxelGrid()
  let stamp
  function reset(){
    grid.clear()
    history.value=null
    stamp=null
  }
  const accumulate=computed(()=>!task.value.rgbMapping&&!task.value.preview&&!resultId.value&&
    ['idle','offline','starting','recording'].includes(task.value.phase))
  // Keep the last accumulation through stop, clear it across jobs or odom sessions.
  watch([()=>device.panel.identity,()=>device.connected,()=>task.value.job,
    ()=>task.value.phase==='starting',()=>!!task.value.preview||!!resultId.value],reset,{flush:'sync'})
  const preview=computed(()=>device.connected&&
    (panes.value.includes('live')||accumulate.value&&panes.value.includes('cloud')))

  watch([preview,()=>device.panel.identity,visibility,retry],([on,,visible],_,cleanup)=>{
    live.value=null
    message.value=''
    if(!on||visible!=='visible')return
    message.value='正在连接雷达…'
    const ws=new WebSocket(new URL('/api/capture/cloud',location.href).href.replace(/^http/,'ws'))
    let timer
    function next(){
      if(ws.readyState!==WebSocket.OPEN)return
      ws.send('next')
      timer=setTimeout(()=>{
        live.value=null
        message.value='等待雷达更新'
      },2500)
    }
    ws.onopen=next
    ws.onmessage=event=>{
      clearTimeout(timer)
      let packet
      try{packet=JSON.parse(event.data)}
      catch{
        live.value=null
        message.value='雷达预览格式不匹配，请重启工作台服务'
        return
      }
      const scan=previewFrame(packet.data)
      live.value=scan&&packet.pose?{xyz:scan.xyz,pose:packet.pose}:null
      message.value=!scan?'等待雷达点云':!packet.calibrated?'缺少雷达安装高度标定':!packet.pose?'等待同步位姿':''
      if(scan&&accumulate.value){
        const time=BigInt(packet.stamp)
        if(stamp!=null&&time<stamp)reset()
        stamp=time
        const before=grid.length
        grid.accumulate(scan.xyz)
        if(grid.length!==before)history.value={xyz:grid.xyz,step:cellSize,cameraInit:false}
      }
      next()
    }
    ws.onclose=event=>{
      clearTimeout(timer)
      live.value=null
      message.value=event.reason||'实时预览已断开'
      if(event.code!==1008)timer=setTimeout(()=>retry.value++,4000)
    }
    cleanup(()=>{
      clearTimeout(timer)
      ws.onopen=ws.onmessage=ws.onclose=null
      ws.close()
    })
  },{immediate:true,flush:'sync'})

  watch([resultId,()=>staticMap.value?.id],async([id,mapId],[previousId],cleanup)=>{
    if(id!==previousId)saved.value=null
    resultMessage.value=''
    if(!id)return
    const request=new AbortController()
    cleanup(()=>request.abort())
    resultMessage.value='读取建图结果…'
    try{
      const xyz=await mapCloud(mapId||id,staticMap.value?.staticPoints,request.signal)
      if(!request.signal.aborted)saved.value={xyz,cameraInit:!mapId}
    }catch(e){
      if(!request.signal.aborted)resultMessage.value=e.message
    }
  },{immediate:true})
  return {history,live,saved,message,resultMessage}
}
