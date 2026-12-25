<script setup>
import Button from '../../shared/ui/Button.vue'
import {computed,ref,watch,watchEffect} from 'vue'
import {useElementSize} from '@vueuse/core'
import {SvgIcon} from '../../app/workspace.js'

const {points,trace,plan,telemetry,stations,grid,scene,compact}=defineProps({
  points:Array,trace:Boolean,plan:Array,telemetry:Array,stations:Array,grid:Object,scene:Boolean,compact:Boolean
})
const emit=defineEmits(['select'])
const plot=ref(),surface=ref(),cursor=ref(0),zoom=ref(1),pan=ref([0,0]),showPlan=ref(true)
const {width,height}=useElementSize(plot)
const routeView=computed(()=>!compact&&stations?.length>1)
const selectable=i=>routeView.value&&!!stations[i]?.id
const fit=()=>{pan.value=[0,0];zoom.value=1}
watch(()=>points,()=>{cursor.value=Math.max(0,points.length-1);fit()},{immediate:true})
const frame=computed(()=>{
  const data=points.concat(plan||[])
  if(!data.length)return null
  const xs=data.map(p=>p[0]),ys=data.map(p=>p[1])
  const left=Math.min(...xs),bottom=Math.min(...ys)
  const w=Math.max(...xs)-left,h=Math.max(...ys)-bottom
  const [dx,dy]=pan.value
  const inset=compact?36:164
  const scale=zoom.value*Math.min(Math.max(12,width.value-inset)/Math.max(2,w),Math.max(12,height.value-inset)/Math.max(2,h))
  const at=([x,y])=>[width.value/2+dx+(x-left-w/2)*scale,height.value/2+dy-(y-bottom-h/2)*scale]
  const span=80/scale,power=10**Math.floor(Math.log10(span))
  const unit=[5,2,1].find(n=>n*power<=span)*power
  return {scale,at,bar:Math.round(unit*scale),distance:+unit.toPrecision(3),
    line:points.map(at),plan:plan?.map(at)}
})
const selected=computed(()=>points[cursor.value])
const sample=computed(()=>telemetry?.[cursor.value])
const num=(value,unit)=>Number.isFinite(value)?value.toFixed(2)+' '+unit:'—'
function magnify(k){zoom.value=Math.max(.2,Math.min(50,zoom.value*k))}
let drag
function start(e){
  if(!e.isPrimary||e.button!==0||e.target.closest('button,input,label,[role=button]'))return
  e.currentTarget.setPointerCapture(e.pointerId)
  drag=[pan.value[0]-e.clientX,pan.value[1]-e.clientY]
}
function move(e){
  if(drag&&e.currentTarget.hasPointerCapture(e.pointerId))
    pan.value=[drag[0]+e.clientX,drag[1]+e.clientY]
}
// The stored grid uses map coordinates and bottom-up rows. Registration is checked by the caller.
const mapStyle=computed(()=>{
  if(!grid||!frame.value)return
  const [x,y]=frame.value.at(grid.origin),scale=grid.resolution*frame.value.scale
  return {left:x+'px',top:y-grid.height*scale+'px',width:grid.width*scale+'px',height:grid.height*scale+'px'}
})
watchEffect(()=>{
  if(!grid||!surface.value)return
  const c=surface.value,ctx=c.getContext('2d')
  const w=c.width=grid.width,h=c.height=grid.height
  const image=ctx.createImageData(w,h)
  const palette={0:[162,187,210,255],254:[38,66,92,255]}
  for(let i=0;i<grid.pixels.length;i++){
    const color=palette[grid.pixels[i]]
    if(color)image.data.set(color,4*((h-1-Math.floor(i/w))*w+i%w))
  }
  ctx.putImageData(image,0,0)
})
</script>

<template>
  <figure :class="{compact}">
    <div ref="plot" class="patrolPlot" @pointerdown="start" @pointermove="move" @lostpointercapture="drag=null"
         @wheel.prevent="magnify($event.deltaY>0 ? .85 : 1/.85)">
      <canvas v-if="mapStyle" ref="surface" :style="mapStyle"/>
      <svg v-if="frame" class="geometry" width="100%" height="100%" :role="trace?'img':'group'"
           :aria-label="trace?'任务轨迹':points.length>1?'巡检站序示意':'巡检点位置'">
        <polyline v-if="trace&&points.length" :points="frame.line.join(' ')" fill="none" stroke="#39d7c5" stroke-width="3" stroke-linejoin="round"/>
        <polyline v-if="trace&&showPlan&&frame.plan?.length" :points="frame.plan.join(' ')" fill="none" stroke="#8eb7ff" stroke-width="2" stroke-dasharray="8 6"/>
        <template v-if="trace&&points.length">
          <circle v-for="i in (points.length>1?[0,points.length-1]:[0])" :key="i" :cx="frame.line[i][0]" :cy="frame.line[i][1]" r="6" :fill="i?'#ffb657':'#35d0b2'" stroke="#fff"/>
          <circle v-if="!compact" :cx="frame.line[cursor][0]" :cy="frame.line[cursor][1]" r="9" stroke="#fff" fill="#245ace" stroke-width="2.5"/>
        </template>
        <template v-if="!trace">
          <polyline :points="frame.line.join(' ')" fill="none" stroke="#91bfff" stroke-dasharray="6 6" stroke-width="2.5"/>
          <g v-for="([x,y],i) in frame.line" :key="i" :transform="'translate('+x+' '+y+')'"
             :role="selectable(i)?'button':null" :aria-label="stations?.[i]?.name" :tabindex="selectable(i)?0:null"
             @click="selectable(i)&&emit('select',stations[i].id)" @keydown.enter="selectable(i)&&emit('select',stations[i].id)">
            <title>{{stations?.[i]?.name}}</title>
            <path v-if="!compact&&stations?.[i]?.yaw!=null" d="M15 -6 L27 0 L15 6Z" fill="#ffca6e" :transform="`rotate(${-stations[i].yaw})`"/>
            <circle :r="compact?10:14" fill="#205dce" stroke="white" stroke-width="2"/>
            <text text-anchor="middle" y="4.5" font-size="13" fill="#fff">{{ i+1 }}</text>
            <text v-if="!compact&&stations?.[i]" text-anchor="middle" y="38" font-size="13" fill="#fff" paint-order="stroke" stroke="#13253c" stroke-width="5">
              {{ stations[i].name.length>12?stations[i].name.slice(0,11)+'…':stations[i].name }}
            </text>
          </g>
        </template>
      </svg>
      <p v-else>未记录可显示的轨迹</p>
      <div v-if="!compact" class="plotKey">
        <span>{{grid?'导航栅格':'地图坐标系'}}</span>
        <template v-if="trace">
          <span v-if="points.length" class="actual">{{scene?'定位轨迹':telemetry?'预演轨迹':'运动轨迹'}}</span>
          <label v-if="plan?.length"><input type="checkbox" v-model="showPlan">初始计划</label>
        </template>
        <span v-else-if="routeView">站序示意</span>
      </div>
      <div v-if="frame&&!compact" class="scaleBar"><i :style="{width:frame.bar+'px'}"></i>{{frame.distance}} m</div>
      <div v-if="frame&&!compact" class="tools">
        <Button variant="ghost" size="icon-sm" aria-label="放大" @click="magnify(1.4)"><SvgIcon name="plus"/></Button>
        <Button variant="ghost" size="icon-sm" aria-label="缩小" @click="magnify(1/1.4)"><SvgIcon name="minus"/></Button>
        <Button variant="ghost" size="icon-sm" aria-label="恢复视野" @click="fit"><SvgIcon name="reset"/></Button>
      </div>
    </div>
    <div class="timeline" v-if="!compact&&trace&&selected">
      <input v-if="points.length>1" type="range" min="0" :max="points.length-1" v-model.number="cursor" aria-label="查看轨迹采样点">
      <figcaption>
        <span>{{cursor+1}} / {{points.length}} 点</span>
        <span v-if="sample?.[0]!=null">{{num(sample[0],'s')}}</span>
        <span>X / Y　{{selected.map(n=>n.toFixed(2)).join(' / ')}} m</span>
        <span v-if="sample">速度　{{num(sample?.[1],'m/s')}}</span>
        <span v-if="scene&&sample?.[2]!=null">定位 σ　{{num(sample?.[2],'m')}}</span>
        <span v-if="scene&&sample">接触步数　{{sample?.[3]??'—'}}</span>
      </figcaption>
    </div>
  </figure>
</template>

<style scoped>
figure{width:100%;height:100%;margin:0;min-width:0;min-height:0;display:flex;flex-direction:column}
.compact{pointer-events:none}
.compact .patrolPlot{position:absolute;inset:0}
.patrolPlot{position:relative;display:block;overflow:hidden;min-height:0;flex:1;background-color:#12253b;background-image:linear-gradient(#9abce613 1px,transparent 1px),linear-gradient(90deg,#9abce613 1px,transparent 1px);background-size:32px 32px;cursor:grab;touch-action:none;user-select:none}
.patrolPlot:active{cursor:grabbing}
.geometry,canvas{position:absolute;display:block}
canvas{image-rendering:pixelated}
g[role=button]{cursor:pointer}
g[role=button]:is(:hover,:focus) circle{fill:#008672}
.plotKey,.scaleBar,.tools{position:absolute;display:flex;align-items:center;color:#e1edfc;background:#0d1e34ef;border:1px solid #ffffff30;border-radius:8px;font-size:13px}
.plotKey{top:16px;left:16px;gap:18px;padding:9px 14px;cursor:default}
.plotKey label,.actual{display:flex;align-items:center;gap:6px;white-space:nowrap}
.plotKey label{cursor:pointer;color:#aac8ff}
.plotKey input{margin:0;accent-color:#497fe0}
.actual::before{content:'';width:15px;height:3px;background:#39d7c5}
.scaleBar{left:16px;bottom:16px;gap:8px;padding:5px 10px;font-size:12px}
.scaleBar i{height:6px;border:1.5px solid #fff;border-top:none}
.tools{right:16px;bottom:16px;flex-direction:column}
.tools button{background:none;padding:0;color:inherit;border:0;width:34px;height:34px;display:grid;place-items:center}
.tools button:hover{background:#ffffff1a}
p{margin:0;display:grid;place-items:center;height:100%;color:#c0d0e5}
.timeline{padding:12px var(--pad) 15px;border-top:1px solid var(--edge)}
.timeline input{display:block;accent-color:var(--brand);margin:0 0 10px;padding:0;width:100%}
figcaption{display:flex;justify-content:space-between;gap:10px 16px;flex-wrap:wrap;font-size:12px;color:var(--muted)}
</style>
