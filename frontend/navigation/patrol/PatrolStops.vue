<script setup>
import {computed,nextTick,onBeforeUnmount,ref,useTemplateRef,watch} from 'vue'
import {actions as actionNames} from './patrol.js'
import {useEventListener} from '@vueuse/core'
import {selectionKeysActive} from './useSelectionKeys.js'

const props=defineProps({
  points:{type:Array,required:true}, locked:Boolean, single:Boolean,
  actions:Boolean,batch:Object,names:Array, requiredSingle:Boolean, canSave:Boolean, coordinates:Boolean, catalog:Boolean, readonly:Boolean
})
const emit=defineEmits(['change','edit','save','orient','highlight','sortPreview'])
const selected=defineModel('selected',{default:-1})
const list=useTemplateRef('list'),menu=useTemplateRef('menu')
const editing=ref(-1)
const current=computed(()=>props.points[editing.value])
const draggable=computed(()=>!props.batch?.ids&&!props.readonly&&!props.single&&!props.locked&&props.points.length>1)
const label=i=>props.names?.[i]||(props.single?'目标点':'临时站 '+(i+1))
function coordinate(p){
  return props.coordinates&&Number.isFinite(p.x)&&Number.isFinite(p.y)
    ?p.x.toFixed(2)+', '+p.y.toFixed(2)+' m':undefined
}

function showMenu(e,i){
  if(props.locked)return
  selected.value=editing.value=i
  const panel=menu.value
  const anchor=e.currentTarget
  nextTick(()=>{
    if(!current.value||!anchor.isConnected)return
    panel.showPopover()
    const rect=anchor.getBoundingClientRect()
    const top=rect.bottom+4+panel.offsetHeight<=innerHeight?rect.bottom+4:rect.top-panel.offsetHeight-4
    panel.style.top=Math.max(4,top)+'px'
    panel.style.left=Math.max(4,rect.right-panel.offsetWidth)+'px'
    panel.querySelector('button')?.focus({preventScroll:true})
  })
}
function closeMenu(){
  menu.value?.hidePopover()
  editing.value=-1
}
function act(action){
  const i=editing.value
  if(props.locked||!current.value)return
  closeMenu()
  if(action==='remove'){
    selected.value=Math.min(i,props.points.length-2)
    emit('change',props.points.filter((_,index)=>index!==i))
  }else if(action==='free')emit('edit',i,'yaw',null)
  else emit(action,i)
}

// Keep the original row under the pointer. Siblings move into the insertion gap.
const moving=ref(-1),over=ref(-1),offset=ref(0)
let drag,frame,suppressClick=false
function start(e,i){
  if(e.button!==0||!e.isPrimary)return
  suppressClick=false
  if(!draggable.value)return
  const rows=list.value.children
  drag={i,id:e.pointerId,start:e.clientY,y:e.clientY,scroll:list.value.scrollTop,
        pitch:rows[1].offsetTop-rows[0].offsetTop}
  e.currentTarget.setPointerCapture(e.pointerId)
}
function arrange(){
  const {start,y,scroll,pitch,i}=drag
  const delta=y-start+list.value.scrollTop-scroll
  offset.value=Math.min((props.points.length-1-i)*pitch,Math.max(-i*pitch,delta))
  over.value=i+Math.round(offset.value/pitch)
}
function reordered(from,to){
  const next=props.points.slice()
  next.splice(to,0,...next.splice(from,1))
  return next
}
watch(over,to=>{
  if(!props.readonly)emit('sortPreview',to<0?null:reordered(moving.value,to))
})
function autoScroll(){
  const el=list.value,rect=el.getBoundingClientRect()
  const previous=el.scrollTop
  if(drag.y<rect.top+22)el.scrollTop-=6
  else if(drag.y>rect.bottom-22)el.scrollTop+=6
  if(el.scrollTop!==previous)arrange()
  frame=requestAnimationFrame(autoScroll)
}
function slide(e){
  if(!drag||e.pointerId!==drag.id)return
  drag.y=e.clientY
  if(moving.value===-1){
    if(Math.abs(drag.y-drag.start)<4)return
    moving.value=drag.i
    suppressClick=true
    frame=requestAnimationFrame(autoScroll)
  }
  arrange()
}
function rowStyle(i){
  if(!drag||moving.value<0)return
  const from=moving.value,to=over.value
  const shift=i>from&&i<=to?-1:i<from&&i>=to?1:0
  return {transform:'translateY('+(i===from?offset.value:shift*drag.pitch)+'px)'}
}
function cancel(){
  cancelAnimationFrame(frame)
  drag=null
  moving.value=over.value=-1
}
function drop(e){
  if(!drag||drag.id!==e.pointerId)return
  const from=moving.value,to=over.value
  cancel()
  if(from<0||!draggable.value)return
  selected.value=to
  if(from===to)return
  emit('change',reordered(from,to))
}
function select(e,i){
  if(e.detail&&suppressClick)return
  if(props.batch&&(props.batch.ids||e.shiftKey))props.batch.toggle(i)
  else if(!props.single&&selected.value===i)clearSelection()
  else selected.value=i
}
function clearSelection(){
  selected.value=-1
  emit('highlight',-1)
}
useEventListener(window,'blur',cancel)
useEventListener(window,'keydown',e=>{
  if(e.key!=='Escape')return
  cancel()
  if(!props.single&&!props.locked&&selectionKeysActive(list,e))clearSelection()
})
onBeforeUnmount(cancel)
watch([()=>props.points,()=>props.locked,()=>props.single],()=>{cancel();closeMenu()})
watch(selected,i=>list.value?.children[i]?.scrollIntoView({block:'nearest'}),{flush:'post'})
</script>

<template>
  <div class="patrolEditor">
    <ol v-if="points.length" :id="catalog?'routeStops':'patrolList'" class="stopList" @mouseleave="emit('highlight',-1)" ref="list" :aria-label="single?'导航目标':'巡检顺序'"
        :class="{draggable,sorting:moving>=0}" :style="moving>=0?{'--gap-top':over*drag.pitch+'px'}:null">
      <li v-for="(point,i) in points" :key="i" :data-waypoint="i" @mouseenter="emit('highlight',i)" :style="rowStyle(i)"
          :class="{chosen:batch?.ids?batch.ids.has(i):selected===i||single,lifted:moving===i}">
        <input v-if="batch?.ids" type="checkbox" :aria-label="'选择第'+(i+1)+'站'" :checked="batch.ids.has(i)" @change="batch.toggle(i)"/>
        <button type="button" class="station" :title="coordinate(point)" :disabled="locked" :aria-pressed="batch?.ids?batch.ids.has(i):selected===i||single"
                @pointerdown="start($event,i)" @pointermove="slide" @pointerup="drop" @pointercancel="cancel"
                @lostpointercapture="cancel" @click="select($event,i)">
          <svg v-if="!single&&!readonly&&!batch?.ids" class="grip" viewBox="0 0 16 20" aria-hidden="true">
            <path d="M5 4h.1M11 4h.1M5 10h.1M11 10h.1M5 16h.1M11 16h.1"/>
          </svg>
          <span class="stopNumber">{{i+1}}</span>
          <b>{{label(i)}}</b>
          <span v-if="actions&&point.action&&point.action!=='arrive'" class="heading">{{actionNames[point.action]}}</span>
          <span v-else-if="point.yaw!=null" class="heading">定向</span>
        </button>
        <slot name="tools" :index="i" :point="point">
        <button v-if="!readonly&&!batch?.ids" type="button" class="more" :disabled="locked" :aria-label="'编辑第'+(i+1)+'站'"
                :aria-expanded="editing===i" @click="showMenu($event,i)">
          <svg viewBox="0 0 20 20" aria-hidden="true"><path d="M4 10h.1M10 10h.1M16 10h.1"/></svg>
        </button>
        </slot>
      </li>
    </ol>
    <div v-else class="patrolEmpty">{{catalog?'从点位库添加站点':single?'在地图上点选目标':'在地图上点选站点'}}</div>
    <div ref="menu" popover="auto" class="stopMenu ws-menu" @toggle="$event.newState==='closed'&&(editing=-1)">
      <button v-for="(text,key) in (actions?actionNames:{})" :key="key" type="button"
        :aria-pressed="current?.action===key" @click="emit('edit',editing,'action',key);closeMenu()">{{text}}</button>
      <button v-if="canSave" type="button" @click="act('save')">存入点位库</button>
      <button type="button" @click="act('orient')">地图调整朝向</button>
      <button v-if="current&&current.yaw!=null" type="button" @click="act('free')">恢复自由朝向</button>
      <button v-if="!single||!requiredSingle" class="remove" type="button" @click="act('remove')">移除</button>
    </div>
  </div>
</template>

<style scoped>
.patrolEditor{min-width:0}
.stopMenu button[aria-pressed=true]{color:var(--accent);background:var(--tint)}
.stopList{
  --row:44px;position:absolute;inset:0;isolation:isolate;list-style:none;margin:0;padding:0;
  display:grid;align-content:start;grid-template-columns:minmax(0,1fr);gap:2px;overflow:auto;overscroll-behavior:contain;scrollbar-width:thin
}
.stopList input{width:16px;height:16px;accent-color:var(--accent);margin:0 9px;cursor:pointer}
.stopList li{position:relative;display:flex;align-items:center;min-width:0;height:var(--row);border-radius:9px;padding:0 4px}
.stopList button{display:flex;align-items:center;margin:0;gap:9px;color:var(--ink);border:none;border-radius:7px;background:transparent;font:inherit;cursor:pointer;padding:0}
.stopList .station{flex:1;min-width:0;height:100%;padding-left:3px;justify-content:flex-start;user-select:none}
.stopList.draggable .station{cursor:grab;touch-action:none}
.stopList .station b{overflow:hidden;text-overflow:ellipsis;white-space:nowrap;font-weight:500;font-size:15px}
.stopList .heading{margin-left:auto;font-size:12px;color:var(--muted)}
.stopList svg{width:16px;height:18px;flex:none;stroke:currentColor;stroke-width:2.6;stroke-linecap:round;fill:none}
.stopList .grip{color:#93a6bf;margin-right:-5px}
.stopList .more{height:32px;width:32px;justify-content:center;color:var(--muted)}
.stopList .more:hover,.stopList li:hover{background:var(--surface,#f3f6fb)}
.stopList .stopNumber{display:grid;place-items:center;font:600 12px/1 system-ui;width:23px;height:23px;flex:none;border-radius:50%;background:var(--surface,#e9eff8);color:var(--muted)}
.stopList:not(.sorting) li:not(:last-child) .stopNumber:after{content:'';position:absolute;top:calc(50% + 11.5px);height:calc(var(--row) - 21px);width:1px;background:var(--edge)}
.stopList li.chosen{background:var(--tint,#ebf2ff)}
.stopList .chosen b,.stopList .lifted b{color:var(--accent,var(--brand))}
.stopList :is(.chosen,.lifted) .stopNumber{color:white;background:var(--brand)}
.stopList.sorting:before{content:'';position:absolute;top:var(--gap-top);left:0;right:0;height:var(--row);box-sizing:border-box;border:1px dashed var(--brand);border-radius:9px;background:var(--tint)}
.stopList.sorting li:not(.lifted){transition:transform .14s ease}
.stopList li.lifted{z-index:1;background:var(--panel,#fff);box-shadow:inset 0 0 0 1px var(--brand),0 6px 18px #173a672b}
.stopList .lifted .station{cursor:grabbing}
.stopMenu{position:fixed;inset:auto;margin:0;min-width:152px}
.patrolEmpty{position:absolute;inset:0;display:grid;place-items:center;text-align:center;color:var(--muted);font-size:13px}
</style>
