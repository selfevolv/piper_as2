<script setup>
import Button from '../../shared/ui/Button.vue'
import {computed,ref,shallowRef,reactive,watch,onMounted,onBeforeUnmount} from 'vue'
import {useResizeObserver} from '@vueuse/core'
import {world} from '../../shared/renderers/world.js'
import {arena,laserHit,sceneCatalog,sceneFor} from '../../simulation/scenes/scenes.js'
import {fields} from '../library/library.js'
import Timeline from './Timeline.vue'
import ResourceFacts from '../library/ResourceFacts.vue'

const {item,items,positions}=defineProps({item:Object,items:Array,positions:Map})
defineEmits(['select'])
const host=ref(),viewport=ref(),canvas=ref(),player=ref(),flat=ref(false),failed=ref(false)
const ui=reactive({lens:'follow',scene:arena})
const frame=shallowRef(),events=shallowRef([]),position=ref(positions.get(item.id)||0),error=ref('')
const readError=ref('')
const tracks=computed(()=>[['事件',events.value.map(e=>e[0]),'#e69932']])
const controller=new AbortController()
const busy=ref(false)
let page,scene
function paint(canvas,s){
  const w=canvas.width=canvas.clientWidth*1.5,h=canvas.height=canvas.clientHeight*1.5
  if(!w||!h)return
  const ctx=canvas.getContext('2d'),[x,y,yaw]=s.truth
  const scale=Math.min(w/14,h/10)
  ctx.fillStyle='#13263d';ctx.fillRect(0,0,w,h)
  ctx.translate(w/2,h/2);ctx.scale(scale,-scale);ctx.translate(-x,-y)
  ctx.lineWidth=1/scale
  for(let i=-18;i<=18;i++){
    ctx.strokeStyle='#263c56';ctx.beginPath();ctx.moveTo(x+i,y-18);ctx.lineTo(x+i,y+18);ctx.moveTo(x-18,y+i);ctx.lineTo(x+18,y+i);ctx.stroke()
  }
  ctx.fillStyle='#8ca1bc'
  for(const [a,b,c,d] of s.walls)ctx.fillRect(a,b,c-a,d-b)
  for(const [path,color] of [[s.path,'#6c98ff'],[s.trail,'#37d6ce']]){
    ctx.beginPath();ctx.strokeStyle=color;ctx.lineWidth=3/scale
    for(const [a,b] of path)ctx.lineTo(a,b)
    ctx.stroke()
  }
  ctx.translate(x,y);ctx.rotate(yaw)
  ctx.fillStyle='#3edccb'
  s.scan.forEach((r,i)=>{
    if(!laserHit(r))return
    const t=2*Math.PI*i/s.scan.length-Math.PI
    ctx.fillRect(r*Math.cos(t),r*Math.sin(t),.04,.04)
  })
  ctx.fillStyle='white';ctx.beginPath();ctx.moveTo(.32,0);ctx.lineTo(-.19,.19);ctx.lineTo(-.12,0);ctx.lineTo(-.19,-.19);ctx.fill()
}

const details=computed(()=>{
  const s=frame.value
  if(!s)return {}
  const [x,y,a]=s.truth
  const velocity=item.mode!=='mujoco'&&Number.isFinite(s.speed)?s.speed:
    [s.motion?.vx,s.motion?.vy].every(Number.isFinite)?Math.hypot(s.motion.vx,s.motion.vy):null
  return {实验类型:fields(item)['实验类型'],...(s.scene&&{仿真场景:ui.scene.name,场景版本:s.sceneVersion?.slice(0,12)}),
    帧序号:s.frame,仿真时间:s.elapsed.toFixed(2)+' s',
    'X / Y':x.toFixed(2)+' / '+y.toFixed(2)+' m',航向:(a*180/Math.PI).toFixed(1)+'°',
    速度:velocity==null?'—':velocity.toFixed(2)+' m/s',
    定位:s.pose&&s.mapId?('地图 · '+s.mapId.slice(0,8)):'不可用',
    到站进度:s.completed!=null&&s.waypoints?.length?s.completed+' / '+s.waypoints.length*(s.loops||1):'不可用',
    姿态来源:s.angles?'物理反馈':'运动学估计',碰撞接触步数:s.contacts??'不可用',录制模式:item.format}
})
function draw(){
  if(!frame.value)return
  if(flat.value)paint(canvas.value,frame.value)
  else{
    const f=frame.value
    const state=f.motion?f:{...f,motion:{vx:0,vy:0,w:0,phase:0,hz:1,down:0}}
    scene?.update(state,f.goal,true)
  }
}
watch([frame,flat],draw,{flush:'post'})
watch(()=>ui.lens,()=>scene?.draw())
useResizeObserver(canvas,()=>{if(flat.value)draw()})
async function update(ms){
  if(busy.value||controller.signal.aborted)return
  if(!page||ms<page.frames[0].elapsed*1000||ms>page.frames.at(-1).elapsed*1000&&page.start+page.frames.length<=item.frames){
    busy.value=true
    readError.value=''
    try{
      const res=await fetch('./simulation/read?id='+encodeURIComponent(item.id)+'&at='+ms,{signal:controller.signal})
      const data=await res.json()
      if(!data.frames?.length)throw Error(data.error||'暂无可回放的仿真数据')
      if(!page){
        events.value=data.events||[]
        const first=data.frames[0]
        if(first.scene&&first.scene!==arena.id){
          const catalog=await sceneCatalog(controller.signal).catch(()=>[])
          ui.scene=sceneFor(catalog,first)||{id:first.scene,name:first.scene,missing:true}
          if(ui.scene.missing){
            error.value='未安装录制时的场景版本，已切换到二维回放。'
            failed.value=flat.value=true
          }
        }
      }
      page=data
      for(const s of page.frames){
        for(const key of ['walls','path','trail','scan'])if(!Array.isArray(s[key]))s[key]=[]
      }
    }catch(e){
      if(!controller.signal.aborted){
        readError.value=e.message
        player.value?.seek(ms)
      }
      return
    }
    finally{busy.value=false}
    if(ms!==position.value)return update(position.value)
  }
  frame.value=page.frames.findLast(f=>f.elapsed*1000<=ms+.0001)||page.frames[0]
}
function step(delta){
  const next=page.frames[page.frames.indexOf(frame.value)+delta]
  player.value.seek(next?next.elapsed*1000:position.value+delta)
}
watch(position,update,{immediate:true})
onMounted(async()=>{
  try{
    scene=await world(controller.signal,ui,host.value,viewport.value)
    if(controller.signal.aborted)return scene.dispose()
    draw()
  }catch{
    error.value='三维场景不可用，已切换到二维回放。'
    failed.value=flat.value=true
  }
})
onBeforeUnmount(()=>{
  positions.set(item.id,position.value)
  controller.abort()
  scene?.dispose()
})
</script>

<template>
<div class="reviewTools">
  <div class="ws-switch" role="group" aria-label="回放视图">
    <Button variant="ghost" size="sm" :aria-pressed="flat" @click="flat=true">二维地图</Button>
    <Button variant="ghost" size="sm" :aria-pressed="!flat" :disabled="failed" @click="flat=false">三维场景</Button>
  </div>
  <select v-model="ui.lens" :hidden="flat" aria-label="视角">
    <option value="follow">跟随</option><option value="free">自由视角</option><option value="top">俯视</option>
  </select>
  <span class="historySource">仿真 · 只读回放</span>
</div>
<div id="view" ref="viewport"><div id="world" ref="host" :hidden="flat"></div><canvas ref="canvas" id="simMap" :hidden="!flat"></canvas></div>
<aside><h2>仿真状态</h2>
  <p v-if="readError" role="alert">{{ readError }} <Button variant="outline" size="sm" @click="update(position)">重试</Button></p>
  <p v-else-if="!frame" role="status">正在读取仿真记录…</p>
  <p v-if="error||ui.sceneNotice" role="status">{{ error||ui.sceneNotice }}
    <Button variant="outline" size="sm" v-if="ui.sceneError&&!failed" @click="scene.retry()">重试</Button>
  </p>
  <dl><template v-for="(value,label) in details" :key="label"><dt>{{ label }}</dt><dd>{{ value??'—' }}</dd></template></dl>
  <ResourceFacts :item="item" :items="items" links-only @select="$emit('select',$event)"/>
  <div v-if="events.length" class="simEvents">
    <h3>事件</h3>
    <button v-for="[at,name] in events" :key="at+name" class="event" @click="player.seek(at)">{{ (at/1000).toFixed(2) }} s　{{ name }}</button>
  </div>
</aside>
<Timeline ref="player" v-model="position" :duration="item.seconds*1000" :tracks="tracks" @step="step"
  :previous-disabled="busy||!frame||position<=0" :next-disabled="busy||!frame||position>=item.seconds*1000"/>
</template>
