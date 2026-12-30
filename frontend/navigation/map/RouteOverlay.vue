<script setup>
import {computed,ref,watch} from 'vue'
import {useElementSize,useEventListener} from '@vueuse/core'
import {layoutPins} from './pinLayout.js'
import {selectionKeysActive} from '../patrol/useSelectionKeys.js'

const props=defineProps(['bottomInset','batch','placement','catalog','hideLinks','markers','route','selected','editable','projectBack','contains'])
const emit=defineEmits(['select','edit'])
const layer=ref(null),gesture=ref(null)
const points=computed(()=>props.markers.map((xy,i)=>{
  if(!xy||!props.route[i])return null
  const preview=gesture.value?.index===i?gesture.value:null
  const [x,y]=gesture.value?.positions?.get(i)||preview?.position||xy
  return {x,y,yaw:preview?.angle??props.route[i][2]}
}))
const current=computed(()=>props.placement??points.value[props.selected])
const expanded=computed(()=>current.value?.yaw!=null&&!gesture.value?.retract)
const pinRadius=16
const {width,height}=useElementSize(layer)
const labels=computed(()=>layoutPins(points.value,width.value,height.value,{
  radius:pinRadius,bottom:props.bottomInset,fixed:props.editable&&!props.batch?.ids?props.selected:-1,
  ring:expanded.value&&!collapsed.value&&!props.placement?40:0
}))
const leaders=computed(()=>labels.value.flatMap((p,i)=>p?.anchor?[{p,i}]:[]))
// Deform only the visual ticks. Editing still follows the exact pointer angle.
const ticks=Array.from({length:16},(_,i)=>i*360/16)
const dots=computed(()=>{
  const yaw=current.value?.yaw??45
  return ticks.map(angle=>{
    const delta=(yaw-angle+540)%360-180
    const distance=Math.abs(delta)
    const pull=Math.max(0,1-distance/70)**2
    const radians=(angle+delta*pull*.46)*Math.PI/180
    const radius=31+pull*5
    return {
      x:40+radius*Math.cos(radians),y:40-radius*Math.sin(radians),
      light:current.value?.yaw==null?0:pull,
      // Let the handle replace the nearest dot instead of overlapping it.
      opacity:Math.min(1,Math.max(0,(distance-11)/10))
    }
  })
})
const segments=computed(()=>points.value.flatMap((b,i)=>{
  const a=points.value[i-1]
  if(!a||!b)return []
  return [{a,b}]
}))
const turning=ref(false),collapsed=ref(false)
function dismiss(){
  cancel()
  collapsed.value=true
}
function adjust(e){
  const delta={ArrowUp:1,ArrowRight:-1,ArrowDown:-1,ArrowLeft:1}[e.key]
  if(!delta)return
  e.preventDefault()
  const angle=(current.value.yaw??0)+delta*(e.shiftKey?10:1)
  emit('edit',props.selected,{yaw:angle>180?angle-360:angle< -180?angle+360:angle})
}
function orient(){
  collapsed.value=false
  turning.value=true
}
const rect=computed(()=>{
  const g=gesture.value
  if(!g?.box)return null
  return {left:Math.min(g.x,g.toX),top:Math.min(g.y,g.toY),width:Math.abs(g.x-g.toX),height:Math.abs(g.y-g.toY)}
})
const highlighted=computed(()=>{
  const r=rect.value
  if(!r)return props.batch?.ids
  const ids=new Set(gesture.value.base)
  points.value.forEach((p,i)=>{
    if(p&&p.x>=r.left&&p.x<=r.left+r.width&&p.y>=r.top&&p.y<=r.top+r.height)ids.add(i)
  })
  return ids
})
function beginBox(e){
  const b=props.batch
  if(!b||!props.editable||gesture.value||e.button!==0||(!e.shiftKey&&!b.ids))return
  e.stopPropagation()
  const bounds=layer.value.getBoundingClientRect()
  const x=e.clientX-bounds.left,y=e.clientY-bounds.top
  layer.value.setPointerCapture(e.pointerId)
  gesture.value={box:true,id:e.pointerId,x,y,toX:x,toY:y,startX:e.clientX,startY:e.clientY,
    base:e.shiftKey?b.ids:null}
}
function moveBatch(g,dx,dy){
  if(g.box){g.toX=g.x+dx;g.toY=g.y+dy;return}
  if(!g.group||(!g.positions&&Math.hypot(dx,dy)<3))return
  g.positions=new Map()
  g.changes=new Map()
  g.invalid=false
  for(const [i,[x,y]] of g.group){
    const pos=[x+dx,y+dy]
    const [mx,my]=props.projectBack(pos).map(v=>+v.toFixed(3))
    if(!props.contains([mx,my]))g.invalid=true
    g.positions.set(i,pos)
    g.changes.set(i,{x:mx,y:my})
  }
}
defineExpose({orient,dismiss,beginBox})
function cancel(){
  gesture.value=null
  turning.value=false
}
useEventListener(window,'keydown',e=>{if(e.key==='Escape'&&selectionKeysActive(layer,e))dismiss()})
watch([()=>props.editable,()=>props.route.length],()=>{cancel();collapsed.value=false})
watch(()=>props.selected,i=>{collapsed.value=false;if(gesture.value?.index!==i)cancel()})
watch(()=>props.batch?.ids,()=>{if(gesture.value?.batch||gesture.value?.box)cancel()})
function pressPin(e,index){
  if(props.batch&&(props.batch.ids||e.shiftKey)){
    if(e.button!==0||gesture.value)return
    e.currentTarget.setPointerCapture(e.pointerId)
    const ids=props.batch.ids
    gesture.value={batch:true,index,id:e.pointerId,startX:e.clientX,startY:e.clientY,
      group:ids?.has(index)&&!e.shiftKey?new Map([...ids].map(i=>[i,props.markers[i]])):null}
    return
  }
  const rect=e.currentTarget.getBoundingClientRect()
  const distance=Math.hypot(e.clientX-rect.left-rect.width/2,e.clientY-rect.top-rect.height/2)
  const rim=index===props.selected&&points.value[index].yaw==null&&distance>=pinRadius-5
  if(!begin(e,index,rim,rim))return
  // A second press can still turn into a drag. Toggle only on a plain release.
  if(index===props.selected)gesture.value.reselect=true
  else emit('select',index)
}
function begin(e,index,turn=false,handle=false){
  if(props.catalog)return
  if(e.button!==0||!props.editable||gesture.value||!points.value[index])return
  collapsed.value=false
  const {x,y}=points.value[index]
  e.currentTarget.setPointerCapture(e.pointerId)
  gesture.value={id:e.pointerId,index,turn,handle,x,y,startX:e.clientX,startY:e.clientY}
  return true
}
function move(e){
  const g=gesture.value
  if(!g||g.id!==e.pointerId)return
  const dx=e.clientX-g.startX,dy=e.clientY-g.startY
  if(g.box||g.batch)return moveBatch(g,dx,dy)
  if((!g.turn||g.handle)&&!g.position&&g.angle==null&&Math.hypot(dx,dy)<3)return
  if(g.turn){
    const rect=layer.value.getBoundingClientRect()
    const x=e.clientX-rect.left-g.x,y=g.y-e.clientY+rect.top
    const distance=Math.hypot(x,y)
    g.retract=distance<=pinRadius
    if(!g.retract)g.angle=Math.round(Math.atan2(y,x)*180/Math.PI)
  }else{
    g.position=[g.x+dx,g.y+dy]
    g.invalid=!props.contains(props.projectBack(g.position))
  }
}
function finish(e){
  const g=gesture.value
  if(!g||g.id!==e.pointerId)return
  move(e)
  const ids=highlighted.value
  gesture.value=null
  if(g.box){
    if(ids.size)props.batch?.select(ids)
    else props.batch?.exit()
    return
  }
  if(g.batch){
    if(!g.positions)props.batch?.toggle(g.index)
    else if(!g.invalid)props.batch?.move(g.changes)
    return
  }
  if(!props.editable||g.invalid)return
  if(g.turn)turning.value=false
  if(g.retract||g.angle!=null)emit('edit',g.index,{yaw:g.retract?null:g.angle})
  else if(g.position){
    const [x,y]=props.projectBack(g.position)
    emit('edit',g.index,{x:+x.toFixed(3),y:+y.toFixed(3)})
  }else if(g.reselect)emit('select',g.index)
}
</script>

<template>
  <div ref="layer" class="overlay" :class="{turning:turning&&current}" @pointermove="move" @pointerup="finish"
       @pointercancel="cancel" @lostpointercapture="gesture=null" @pointerdown.self="begin($event,selected,true)">
    <div v-if="rect" class="selectionBox" :style="{left:rect.left+'px',top:rect.top+'px',width:rect.width+'px',height:rect.height+'px'}"/>
    <svg v-if="!hideLinks" class="links" aria-hidden="true">
      <line v-for="({a,b},i) in segments" :key="i" :x1="a.x" :y1="a.y" :x2="b.x" :y2="b.y"/>
    </svg>
    <svg v-if="leaders.length" class="leaders" aria-hidden="true">
      <g v-for="{p,i} in leaders" :key="i" :class="{active:highlighted?highlighted.has(i):i===selected}">
        <line :x1="p.x" :y1="p.y" :x2="p.anchor.x" :y2="p.anchor.y"/>
        <circle :cx="p.anchor.x" :cy="p.anchor.y" r="3"/>
      </g>
    </svg>
    <template v-for="(p,i) in labels" :key="i">
      <button v-if="p" class="pin" :class="{chosen:highlighted?highlighted.has(i):i===selected,directed:i===selected&&editable&&!collapsed,free:p.yaw==null,retract:i===selected&&gesture?.retract,invalid:gesture?.invalid&&(gesture.index===i||gesture.positions?.has(i))}"
              :style="{left:p.x+'px',top:p.y+'px'}" :disabled="!editable" :aria-label="'地图第'+(i+1)+'站'"
              :aria-pressed="highlighted?highlighted.has(i):i===selected" :title="editable&&i===selected&&p.yaw==null&&!gesture?'拖动边缘设置朝向，拖动中心移动点位':undefined"
              @pointerdown="pressPin($event,i)" @click="(!$event.detail||catalog&&!batch?.ids&&!$event.shiftKey)&&(batch?.ids?batch.toggle(i):emit('select',i))">
        <span>{{i+1}}</span>
        <svg v-if="p.yaw!=null" viewBox="-14 -14 28 28" :style="{transform:'rotate('+(-p.yaw)+'deg)'}" aria-hidden="true">
          <circle cx="14" cy="0" r="3"/>
        </svg>
      </button>
    </template>
    <div v-if="!highlighted&&editable&&current&&(placement||!collapsed)" class="heading-ring" :class="{expanded}"
         :style="{left:current.x+'px',top:current.y+'px','--yaw':-(current.yaw??45)+'deg'}">
      <svg viewBox="0 0 80 80" aria-hidden="true">
        <circle v-for="(dot,i) in dots" :key="i" class="tick" r="1.8"
                :style="{cx:dot.x+'px',cy:dot.y+'px','--light':dot.light,'--visibility':dot.opacity}"/>
      </svg>
      <span v-if="placement" class="handle preview" aria-hidden="true"/>
      <button type="button" v-else-if="current.yaw!=null" class="handle" aria-label="调整朝向"
              :title="gesture?undefined:'拖动调整朝向，拉回中心恢复自由朝向'" @pointerdown="begin($event,selected,true,true)"
              @keydown="adjust" @click="e=>{if(!e.detail)orient()}">
      </button>
      <output v-if="expanded&&gesture?.angle!=null">{{gesture.angle}}°</output>
    </div>
  </div>
</template>

<style scoped>
.overlay,.links,.leaders{position:absolute;inset:0;width:100%;height:100%;pointer-events:none}
.leaders{color:#bbd9ff;filter:drop-shadow(0 1px 1px #00162b)}
.leaders line{stroke:currentColor;stroke-width:1.5}
.leaders circle{fill:currentColor;stroke:#102846}
.leaders .active{color:#58aaff;stroke:#fff}
.leaders .active line{stroke-width:3}
.leaders .active circle{stroke:#fff;r:4px}
.selectionBox{position:absolute;background:#448aff30;border:1px solid #76b5ff;border-radius:4px;box-sizing:border-box}
.links line{stroke:#79b4ff;stroke-width:2;stroke-dasharray:6 6;stroke-linecap:round}
.overlay .pin{position:absolute;transform:translate(-50%,-50%);width:32px;height:32px;min-height:0;box-sizing:border-box;
  display:grid;place-items:center;padding:0;border:1.5px solid #b9d6ff;border-radius:50%;background:#192e49;
  color:#edf6ff;font:600 14px/1 system-ui;font-variant-numeric:tabular-nums;opacity:1;touch-action:none;
  box-shadow:0 2px 5px #08172a55}
.pin:enabled{pointer-events:auto;cursor:grab}
.pin:active{cursor:grabbing}
.pin svg{position:absolute;inset:0;width:100%;height:100%;overflow:visible;fill:#88caff;stroke:#122946;stroke-width:1.5;pointer-events:none}
.overlay .pin.chosen{z-index:1;background:linear-gradient(#428cff,#2161d7);color:white;border-color:#e0efff;
  box-shadow:0 0 0 3px #408afa40,0 3px 8px #08193166,inset 0 1px #ffffff33}
.pin.chosen.free:enabled::before{content:'';position:absolute;inset:-6px;border-radius:50%;cursor:crosshair}
.pin.chosen.free:enabled span{position:relative;display:grid;place-items:center;width:22px;height:22px;border-radius:50%;cursor:grab}
.pin.chosen.free:enabled span:active{cursor:grabbing}
.pin.chosen.free:enabled:hover:not(:has(span:hover))::before{box-shadow:inset 0 0 0 2px #98d0ff99}
.overlay .pin.retract{box-shadow:0 0 0 5px #83c8ff66,0 0 14px #428aff}
.overlay .pin.directed svg{visibility:hidden}
.overlay .pin.invalid{background:#c94444}
.overlay.turning{pointer-events:auto;cursor:crosshair;touch-action:none}
.turning .pin{pointer-events:none}
.heading-ring{position:absolute;z-index:2;transform:translate(-50%,-50%);width:80px;height:80px;pointer-events:none}
.heading-ring>svg{display:block;width:100%;height:100%;transform:scale(.22);opacity:0}
.heading-ring.expanded>svg{transform:scale(1);opacity:1}
.heading-ring:not(.expanded) .handle{opacity:0;pointer-events:none}
.tick{r:calc(1.8px + 2px * var(--light));opacity:calc((.46 + .8 * var(--light)) * var(--visibility));
  fill:color-mix(in srgb,#66bbff calc(150% * var(--light)),#c0ccdc)}
.overlay .handle{position:absolute;left:28px;top:28px;width:24px;height:24px;min-height:0;display:grid;place-items:center;
  padding:0;border:none;border-radius:50%;background:transparent;box-shadow:none;pointer-events:auto;touch-action:none;
  transform:rotate(var(--yaw)) translateX(36px);cursor:grab}
.overlay .handle.preview{pointer-events:none}
.handle::after{content:'';width:11px;height:11px;box-sizing:border-box;border-radius:50%;background:#72bcff;
  border:1.5px solid #e3f4ff;box-shadow:0 0 0 4px #4292ff35,0 0 12px #379affbd}
.handle:hover::after,.handle:active::after{transform:scale(1.18);box-shadow:0 0 0 4px #4292ff45,0 0 14px #379affcc}
@media (prefers-reduced-motion:no-preference){
  .heading-ring>svg{transition:transform 170ms ease-in,opacity 150ms ease-in}
  .heading-ring.expanded>svg{transition:transform 240ms cubic-bezier(.16,.9,.28,1.16),opacity 160ms ease-out}
  .tick{transition:cx 120ms ease-out,cy 120ms ease-out,r 130ms ease-out,opacity 160ms ease-out,fill 150ms ease-out}
  .handle::after{transition:transform 120ms ease-out,box-shadow 150ms ease-out}
}
.handle:active{cursor:grabbing}
.heading-ring output{position:absolute;top:50%;left:50%;transform:translate(-50%,-50%) rotate(var(--yaw)) translateX(-59px) rotate(calc(-1 * var(--yaw)));
  padding:3px 7px;border-radius:6px;background:var(--view-tool);color:var(--view-ink);font:600 14px system-ui;white-space:nowrap}
</style>
