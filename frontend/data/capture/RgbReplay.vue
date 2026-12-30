<script setup>
import {computed,onBeforeUnmount,onMounted,ref,shallowRef} from 'vue'
import {useRoute} from 'vue-router'
import {Pause,Play,RotateCcw,Scan,Box} from '@lucide/vue'
import {readNativeRgb,readRgb,rgbScene} from '../../perception/cloud/rgbReplay.js'
import CaptureStage from './CaptureStage.vue'
import RgbLive from './RgbLive.vue'

const props=defineProps({name:String})
const native=/^record-[a-f0-9]{12}$/.test(props.name)
const host=ref(),meta=shallowRef(),error=ref(''),syncing=ref(false),checked=ref(false)
const playing=ref(false),red=ref(useRoute().query.scan!=='0'),overview=ref(native)
const time=ref(0),index=ref(-1),loaded=ref(0)
const rebuilt=ref(false),received=ref(0)
const frames=[],request=new AbortController()
const count=computed(()=>frames[index.value]?.points.toLocaleString()??'0')
const ended=computed(()=>meta.value&&time.value>=meta.value.duration)
let scene,tick,origin,highlight

function show(seconds){
  if(!frames.length)return
  time.value=Math.min(seconds,loaded.value)
  let i=Math.max(0,index.value)
  while(i+1<frames.length&&frames[i+1].time<=time.value)i++
  while(i>0&&frames[i].time>time.value)i--
  const active=red.value&&!ended.value
  if(i!==index.value||active!==highlight){
    index.value=i
    highlight=active
    scene.show(i,active)
  }
}
function pause(){
  playing.value=false
  cancelAnimationFrame(tick)
}
function update(now){
  const seconds=Math.max(0,(now-origin)/1000)
  show(seconds)
  if(ended.value){pause();return}
  if(seconds>loaded.value)origin=now-1000*loaded.value
  tick=requestAnimationFrame(update)
}
function toggle(){
  if(playing.value){pause();return}
  if(ended.value)show(0)
  origin=performance.now()-time.value*1000
  playing.value=true
  tick=requestAnimationFrame(update)
}
function seek(e){
  pause()
  show(e.target.valueAsNumber)
}
function reset(wide){
  overview.value=wide
  scene.reset(wide)
}
function begin(header){
  meta.value=header
  scene=rgbScene(host.value,header)
}
function append(frame){
  scene.append(frame)
  frames.push({time:frame.time,points:(frames.at(-1)?.points||0)+frame.xyz.length/3})
  loaded.value=frame.time
  if(rebuilt.value)received.value=frames.length
  else if(frames.length===1){show(0);toggle()}
}
onMounted(async()=>{
  try{
    const {signal}=request
    const key=encodeURIComponent(props.name)
    if(native){
      const response=await fetch('/api/capture/livo/'+key,{signal})
      if(!response.ok)throw Error('未找到真彩存档')
      const info=await response.json()
      if(!info.rgbVerified){syncing.value=true;return}
      rebuilt.value=!!info.rebuiltFrom
      await readNativeRgb(info,signal,begin,append)
      checked.value=!signal.aborted
      if(checked.value&&rebuilt.value){
        reset(true)
        show(meta.value.duration)
      }
    }else{
      const res=await fetch('/api/capture/rgb/'+key,{signal})
      await readRgb(res,begin,append)
    }
  }catch(e){
    pause()
    if(!request.signal.aborted)error.value=e.message
  }
})
onBeforeUnmount(()=>{request.abort();pause();scene?.dispose()})
</script>

<template>
<section id="taskDesk" class="rgbReplay">
  <CaptureStage recorded>
    <RgbLive v-if="syncing" :archive="name" visible/>
    <template v-else>
    <div ref="host" class="taskCloud"></div>
    <div class="rgbTools">
      <div class="rgbTitle" :title="meta?.recording"><b>{{rebuilt?'重建真彩地图':'累计点云'}}</b>FAST-LIVO2<span v-if="checked">已校验</span></div>
      <div v-if="index>=0" class="actions">
        <button :aria-pressed="red" title="红色标出当前扫描，结束时恢复真彩" @click="red=!red;show(time)"><i/>当前扫描</button>
        <button v-if="!native" title="初始相机视角" :aria-pressed="!overview" @click="reset(false)"><Scan/>前视</button>
        <button title="从外部观察点云" :aria-pressed="overview" @click="reset(true)"><Box/>全景</button>
      </div>
    </div>
    <div v-if="error||index<0" role="status" class="notice">
      {{error||'正在载入真彩点云…'}}
      <span v-if="!error&&received">{{received}} / {{meta.frames}} 帧</span>
    </div>
    </template>
  </CaptureStage>
  <div v-if="meta&&index>=0" class="captureQuality transport">
    <button @click="toggle" :aria-label="playing?'暂停':ended?'重新播放':'播放'" :disabled="index<0||!!error">
      <Pause v-if="playing"/><RotateCcw v-else-if="ended"/><Play v-else/>
    </button>
    <span>{{time.toFixed(2)}} / {{meta.duration.toFixed(2)}} s</span>
    <input type="range" aria-label="真彩回放时间" min="0" :max="meta.duration" :value="time" step="any" @input="seek">
    <span>{{index+1}} / {{meta.frames}} 帧</span>
    <span><b>{{count}}</b> 点</span>
  </div>
</section>
</template>

<style scoped>
#taskDesk.rgbReplay{grid-template-columns:minmax(0,1fr)}
.rgbReplay :deep(#captureStage){position:relative;min-height:0;overflow:hidden;background:black}
.taskCloud{touch-action:none;cursor:grab}
.taskCloud:active{cursor:grabbing}
.rgbTools{position:absolute;inset:14px 16px auto;display:flex;justify-content:space-between;pointer-events:none;font-size:13px;gap:8px}
.rgbTitle,.actions{display:flex;align-items:center;gap:5px;color:#c3c8d1;border:1px solid #ffffff24;border-radius:9px;padding:4px;background:#15161bd9;backdrop-filter:blur(10px)}
.rgbTitle{padding:0 12px;gap:10px}
.rgbTitle b{color:white;font-size:14px;font-weight:600}
.actions{pointer-events:auto}
button{display:flex;align-items:center;background:transparent;color:inherit;border:0;border-radius:6px;height:29px;gap:6px;font:inherit;padding:0 9px;cursor:pointer}
button svg{width:16px;height:16px}
.actions button:is([aria-pressed=true],:hover){color:white;background:#ffffff24}
.actions i{width:7px;height:7px;border-radius:50%;background:#89929c}
.actions [aria-pressed=true] i{background:#ef2929}
.notice{position:absolute;inset:50% auto auto 50%;transform:translate(-50%,-50%);color:white}
.transport{font-variant-numeric:tabular-nums;font-size:13px;min-height:54px}
.transport button{color:var(--brand);background:var(--field)}
.transport input{flex:1;accent-color:var(--brand);cursor:pointer}
.transport span:last-child{min-width:98px;text-align:right}
</style>
