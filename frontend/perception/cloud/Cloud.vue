<script setup>
import Button from '../../shared/ui/Button.vue'
import {onMounted,onBeforeUnmount,useTemplateRef,ref,watch} from 'vue'
import {SvgIcon} from '../../app/workspace.js'
import {lidar} from '../../shared/renderers/scene.js'
import {num,fmt} from '../../app/format.js'

const props=defineProps({replay:Boolean,visible:Boolean,point:Object,state:Object})
const raw=ref(props.replay?1:0),intensity=ref(false),hasIntensity=ref(true)
const message=ref(''),info=ref(''),paused=ref(false),frame=ref(0)
const options=props.replay?'#pointOptions':'#cloudOptions'
const controls=[['plus','zoomIn','放大'],['minus','zoomOut','缩小'],['reset','reset','复位']]
const label=text=>text+(props.replay||text==='复位'?'':'点云')
let cloud,values,cols,inflight,pendingTopic,drawnTopic='',drawnAt=0
function paint(){cloud?.paint(values,cols,intensity.value)}
function clear(text){
  inflight?.abort()
  frame.value=0
  values=null
  drawnTopic=''
  paused.value=false
  info.value=''
  message.value=text
  paint()
}
function pause(){
  const age=(performance.now()-drawnAt)/1000
  const state=props.state
  const present=state.rows.some(r=>r.topic===drawnTopic&&r.selected&&r.present&&r.frames)
  if(!drawnTopic||!['waiting','live'].includes(state.status)||!present||age>3){
    clear(state.source?'等待有效点云':'点云未连接')
    return
  }
  paused.value=true
  message.value='等待新点云 · 上一帧非实时 · '+fmt(age,1)+' 秒前显示'
}
async function refresh(){
  if(!cloud||!props.visible||inflight)return
  const {point,replay}=props
  if(!point)return replay?clear('未录制点云'):pause()
  if(replay&&frame.value===point.frames)return
  if(drawnTopic&&drawnTopic!==point.topic)clear('')
  const path=replay?point.url:'./cloud?seen='+frame.value
  pendingTopic=point.topic
  const controller=inflight=new AbortController()
  try{
    const signal=AbortSignal.any([controller.signal,AbortSignal.timeout(2000)])
    const res=await fetch(path+'&raw='+raw.value,{signal})
    if(controller.signal.aborted||res.status===304||(replay&&path!==props.point?.url))return
    if(res.status!==200)return replay?clear('本地点云暂时不可用'):pause()
    const data=new Float32Array(await res.arrayBuffer()),stride=Number(res.headers.get('X-Columns'))
    if(controller.signal.aborted||![3,4].includes(stride)||(replay&&path!==props.point?.url))return
    frame.value=Number(res.headers.get('X-Sequence'))
    hasIntensity.value=stride===4
    if(stride!==4)intensity.value=false
    values=data
    cols=stride
    paint()
    drawnAt=performance.now()
    drawnTopic=res.headers.get('X-Topic')
    paused.value=false
    message.value=''
    info.value=num(data.length/cols)+' / '+num(Number(res.headers.get('X-Valid-Points')))+' pts · '+(point.frame||'无坐标系')
  }catch{
    if(!controller.signal.aborted)clear('点云读取中断')
  }finally{
    if(inflight===controller){
      inflight=null
      if(replay&&props.point&&path!==props.point.url)refresh()
    }
  }
}
const host=useTemplateRef('host')
onMounted(()=>{
  try{cloud=lidar(host.value)}catch{message.value='WebGL 暂不可用';return}
  watch(intensity,paint)
  watch(raw,()=>{
    inflight?.abort()
    inflight=null
    frame.value=0
    refresh()
  })
  watch(()=>[props.point,props.visible,props.state],()=>{
    // A late response from a previous live topic must not revive a disconnected preview.
    if(!props.replay&&(!props.point||pendingTopic!==props.point.topic)){
      inflight?.abort()
      inflight=null
    }
    refresh()
  },{immediate:true})
})
onBeforeUnmount(()=>{
  inflight?.abort()
  inflight=null
  cloud?.dispose()
})
</script>

<template>
<Teleport :to="options" defer>
  <select id="color" :disabled="replay&&!visible" v-model="intensity" aria-label="着色方式">
    <option :value="false">高度着色</option><option :disabled="!hasIntensity" :value="true">强度着色</option>
  </select>
  <select id="density" :disabled="replay&&!visible" v-model="raw" aria-label="采样">
    <option :value="0">降采样</option><option :value="1">原始点</option>
  </select>
</Teleport>
<div class="plot" id="cloud" ref="host" :class="{paused}" :data-frame="frame" :hidden="!visible">
  <span id="cloudMsg">{{ message }}</span><div id="cloudInfo">{{ info }}</div>
  <Teleport to="#playScene" :disabled="!replay" defer>
    <div v-show="visible" class="stage-zoom">
      <Button variant="ghost" size="icon-sm" v-for="[icon,id,text] in controls" :id="id" :key="id"
        :title="label(text)" :aria-label="label(text)" @click="icon==='reset'?cloud?.reset():cloud?.zoom(icon==='plus' ? .78 : 1/.78)">
        <SvgIcon :name="icon" :size="18"/>
      </Button>
    </div>
  </Teleport>
</div>
</template>
