<script setup>
import {computed,onMounted,onBeforeUnmount,ref,shallowRef,watch} from 'vue'
import {Maximize,LocateFixed} from '@lucide/vue'
import Button from '../../shared/ui/Button.vue'
import {rgbScene,readNativeRange} from '../../perception/cloud/rgbReplay.js'

const props=defineProps({task:Object,archive:String,visible:Boolean,toolbar:String})
const host=ref(),saved=shallowRef(null)
const source=computed(()=>props.archive?saved.value:props.task)
const frames=ref(0),points=ref(0),stamp=ref(0n),issue=ref(''),following=ref(false)
const refresh=ref(0),accumulated=ref(0),receiveHz=ref(0)
const active=computed(()=>source.value?.phase==='recording'&&!source.value.error)
const received=computed(()=>source.value?.rgbReceived||0)
const total=computed(()=>Math.max(frames.value,received.value,source.value?.rgbFrames||0))
const behind=computed(()=>Math.max(0,total.value-frames.value))
const lag=computed(()=>{
  const latest=source.value?.rgbTime||source.value?.rgbStamp
  if(!stamp.value||!latest)return '—'
  return Math.max(0,Number(BigInt(latest)-stamp.value)/1e9+(source.value.rgbAge||0)).toFixed(2)+' s'
})
const verified=computed(()=>source.value?.rgbVerified&&frames.value===received.value&&
  points.value===source.value.rgbReceivedPoints&&stamp.value===BigInt(source.value.rgbStamp))
const warning=computed(()=>source.value?.phase==='offline'?'连接已中断，保留上次画面':issue.value||source.value?.rgbError||
  (source.value?.rgbVerified&&frames.value===received.value&&!verified.value?'真彩累计与存档不一致':''))
const pending=computed(()=>props.archive?'正在读取真彩存档':active.value?
  source.value?.rgbFrames?'正在接收真彩点云':'等待首帧真彩点云':'等待开始建图')
const request=new AbortController()
let scene,timer,sync,fetching=false,ready=false
let redraws=0,previous=0,priorReceived=received.value,lastSample=performance.now(),metrics
function sample(){
  const now=performance.now(),seconds=(now-lastSample)/1000
  refresh.value=Math.round(redraws/seconds)
  receiveHz.value=Math.max(0,(received.value-priorReceived)/seconds).toFixed(1)
  priorReceived=received.value
  accumulated.value=((frames.value-previous)/seconds).toFixed(1)
  previous=frames.value
  redraws=0
  lastSample=now
}
const signal=request.signal
function schedule(delay){
  clearTimeout(timer)
  if(!signal.aborted&&props.visible)timer=setTimeout(next,delay)
}
async function next(){
  if(!ready||fetching||!props.visible||signal.aborted||verified.value)return
  const task=source.value
  if(!task?.job||!task.level||!received.value||task.phase==='offline'||
    frames.value>=received.value)return
  fetching=true
  let delay=0
  try{
    await readNativeRange(task.job,frames.value+1,received.value,stamp.value,signal,(frame,seq)=>{
      scene??=rgbScene(host.value,{level:task.level,onDraw:()=>redraws++})
      scene.append(frame)
      scene.show(seq-1,active.value)
      frames.value=seq
      stamp.value=frame.time
      points.value+=frame.count
    })
    issue.value=''
  }catch(e){
    if(!signal.aborted)issue.value=e.message+'，正在重读第 '+(frames.value+1)+' 帧'
    delay=1000
  }finally{
    fetching=false
    schedule(delay)
  }
}
function overview(){
  scene?.reset(true)
  following.value=false
}
function follow(){
  following.value=!following.value
  scene?.follow(following.value)
}
watch(active,on=>{if(frames.value)scene?.show(frames.value-1,on)})
watch([()=>props.visible,received,()=>source.value?.phase],()=>schedule(0))
async function refreshArchive(){
  try{
    const result=await fetch('/api/capture/livo/'+encodeURIComponent(props.archive),{signal})
    if(!result.ok)throw Error('未找到真彩存档')
    const info=await result.json()
    if(signal.aborted)return
    const syncing=!info.rgbVerified&&!info.rgbIncomplete
    saved.value=syncing?{...info,phase:'recording'}:info
    if(syncing)sync=setTimeout(refreshArchive,100)
  }catch(e){if(!signal.aborted)issue.value=e.message}
}
onMounted(async()=>{
  if(props.archive)await refreshArchive()
  if(signal.aborted)return
  ready=true
  if(!props.archive)metrics=setInterval(sample,1000)
  next()
})
onBeforeUnmount(()=>{
  request.abort()
  clearInterval(metrics)
  clearTimeout(sync)
  clearTimeout(timer)
  scene?.dispose()
})
</script>

<template>
  <div class="rgbSurface" ref="host">
    <div v-if="!frames&&!warning" class="pending">{{ pending }}</div>
    <div class="readout">
      <strong v-if="warning" role="alert">{{ warning }}</strong>
      <div><b>FAST-LIVO2</b>
        <span v-if="saved?.rebuiltFrom">重建真彩</span>
        <span v-if="archive&&active">正在同步存档</span>
        <template v-if="total">
          <span>{{ points.toLocaleString() }} 点</span>
          <span>{{ frames }} / {{ total }} 帧</span>
          <span v-if="verified">已校验</span>
          <template v-else-if="!archive&&source.phase!=='offline'">
            <span>积压 {{ behind }} 帧</span>
            <span>延迟 {{ lag }}</span>
          </template>
        </template>
      </div>
      <div v-if="active&&frames&&!archive">
        <span>接收 {{ receiveHz }} 帧/秒</span>
        <span>累计 {{ accumulated }} 帧/秒</span>
        <span>绘制 {{ refresh }} 次/秒</span>
      </div>
    </div>
  </div>
  <Teleport defer :to="toolbar||'body'" :disabled="!toolbar">
    <div class="tools" :class="{floating:!toolbar}" v-if="frames">
      <Button variant="ghost" size="icon-sm" title="全景斜俯视" aria-label="全景斜俯视" @click="overview"><Maximize/></Button>
      <Button v-if="!archive" variant="ghost" size="icon-sm" title="跟随机器狗" aria-label="跟随机器狗" :aria-pressed="following" @click="follow"><LocateFixed/></Button>
    </div>
  </Teleport>
</template>

<style scoped>
.rgbSurface{position:absolute;inset:0;background:black;color:white;cursor:grab;touch-action:none}
.rgbSurface:active{cursor:grabbing}
.rgbSurface :deep(canvas){width:100%;height:100%;display:block}
.readout,.pending{position:absolute;pointer-events:none;font-size:13px;color:#d4d8de}
.pending{inset:50% auto auto 50%;transform:translate(-50%,-50%)}
.readout{left:14px;bottom:12px;max-width:calc(100% - 28px);font-variant-numeric:tabular-nums;line-height:1.75;background:#000b;padding:3px 8px;border-radius:5px}
.readout div{display:flex;align-items:center;flex-wrap:wrap;gap:0 14px}
.readout b{color:white;font-weight:600}
.readout strong{display:block;color:#ffce89;font-weight:500;font-size:13px;line-height:1.5;overflow-wrap:anywhere;max-height:4.5em;overflow:auto;pointer-events:auto}
.tools{display:flex;gap:3px;align-items:center}
.floating{position:absolute;top:14px;right:14px;background:#15161bd9;border-radius:8px;color:white}
</style>
