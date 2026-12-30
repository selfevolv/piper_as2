<script setup>
import Button from '../ui/Button.vue'

import {computed,nextTick,ref,watch} from 'vue'
import {useElementSize,useEventListener} from '@vueuse/core'
import {SvgIcon} from '../../app/workspace.js'
import {layouts,layoutFor,restoreDeck,changeLayout,replaceView,geometry,clamp} from './deckLayout.js'

const props=defineProps({views:{type:Array,required:true},storageKey:{type:String,required:true},
  defaultLayout:{type:String,default:'horizontal'},toolbar:String})
const emit=defineEmits(['visibility-change'])
const root=ref(),popup=ref(),anchor=ref(),menu=ref(''),focus=ref(''),state=ref()
const ids=computed(()=>props.views.map(v=>v.id))
const capacity=Math.max(...layouts.map(([, ,count])=>count))
const full=computed(()=>state.value.ids.length>=capacity)
const key=computed(()=>'as2.views.'+props.storageKey)
const {width}=useElementSize(root)
const visible=computed(()=>focus.value?[focus.value]:state.value.ids)
const shape=computed(()=>focus.value?geometry({layout:'single'}):geometry(state.value,width.value<700))
const label=id=>props.views.find(v=>v.id===id)?.label
function reset(saved){
  focus.value=''
  state.value=restoreDeck(props.views,props.defaultLayout,saved)
  menu.value=''
}
watch(()=>[key.value,...ids.value].join(':'),()=>{
  let saved
  try{saved=JSON.parse(localStorage.getItem(key.value))}catch{}
  reset(saved)
},{immediate:true})
watch(visible,list=>emit('visibility-change',[...list]),{immediate:true,deep:true})
watch(state,value=>{
  try{localStorage.setItem(key.value,JSON.stringify(value))}catch{}
},{deep:true})
function preset(layout){
  focus.value=''
  changeLayout(state.value,layout,ids.value)
  menu.value=''
}
function toggle(id){
  const deck=state.value
  if(deck.ids.includes(id)&&deck.ids.length===1)return
  focus.value=''
  deck.ids=deck.ids.includes(id)?deck.ids.filter(i=>i!==id):[...deck.ids,id]
  changeLayout(deck,layoutFor(deck.ids.length,props.defaultLayout),ids.value)
}
function reveal(id){
  if(visible.value.includes(id))return
  focus.value=''
  if(!state.value.ids.includes(id)){
    if(full.value)replaceView(state.value,state.value.ids.at(-1),id)
    else toggle(id)
  }
}
defineExpose({reveal,focusView(id){
  reveal(id)
  if(state.value.ids.length>1)focus.value=id
}})
function zoom(id){
  menu.value=''
  if(state.value.ids.length>1)focus.value=focus.value?'':id
}
function select(id){
  replaceView(state.value,menu.value,id)
  if(focus.value)focus.value=id
  menu.value=''
}
function position(){
  if(!popup.value||!anchor.value)return
  const box=anchor.value.getBoundingClientRect(),el=popup.value
  const x=menu.value==='layout'?box.right-el.offsetWidth:box.left
  const y=box.bottom+6+el.offsetHeight<=innerHeight?box.bottom+6:box.top-el.offsetHeight-6
  el.style.left=Math.max(8,Math.min(x,innerWidth-el.offsetWidth-8))+'px'
  el.style.top=Math.max(8,y)+'px'
}
function open(event,id){
  if(id!=='layout'&&event.detail&&dragged)return
  anchor.value=event.currentTarget
  menu.value=menu.value===id?'':id
  nextTick(()=>{
    position()
    if(!event.detail)popup.value?.querySelector('button')?.focus()
  })
}
useEventListener(document,'pointerdown',e=>{
  if(menu.value&&!popup.value?.contains(e.target)&&!anchor.value?.contains(e.target))menu.value=''
},true)
useEventListener(window,'resize',position)
useEventListener(document,'scroll',e=>{if(menu.value&&e.target!==popup.value)position()},true)
useEventListener(document,'keydown',e=>{
  if(e.key!=='Escape'||e.defaultPrevented||document.querySelector('dialog[open]'))return
  if(menu.value){menu.value='';anchor.value?.focus()}
  else focus.value=''
})
function rect(id){
  const box=shape.value.panes[visible.value.indexOf(id)]
  if(!box)return
  const [x,y,w,h]=box
  return {left:x+'%',top:y+'%',width:w+'%',height:h+'%'}
}
const pip=computed(()=>!focus.value&&state.value.layout==='pip'?visible.value[1]:null)
const target=ref('')
let drag,dragged=false
function start(e,mode,id){
  if(e.button!==0||!e.isPrimary)return
  dragged=false
  if(mode==='swap'&&visible.value.length<2)return
  const {left,top,size}=state.value
  drag={mode,id,x:e.clientX,y:e.clientY,box:root.value.getBoundingClientRect(),left,top,size}
  e.currentTarget.setPointerCapture(e.pointerId)
}
function move(e){
  if(!drag||!e.currentTarget.hasPointerCapture(e.pointerId))return
  const {mode,id,x,y,box,left,top,size}=drag
  if(!dragged&&Math.hypot(e.clientX-x,e.clientY-y)<4)return
  dragged=true
  menu.value=''
  const s=state.value,dx=100*(e.clientX-x)/box.width,dy=100*(e.clientY-y)/box.height
  if(mode==='swap'){
    const pane=document.elementFromPoint(e.clientX,e.clientY)?.closest('[data-deck-pane]')
    target.value=pane?.parentElement===root.value&&pane.dataset.deckPane!==id?pane.dataset.deckPane:''
  }else if(mode==='move'){
    s.left=clamp(left+dx,0,100-size)
    s.top=clamp(top+dy,0,100-size)
  }else if(mode==='size'){
    s.size=clamp(size-Math.min(dx,dy),25,Math.min(70,left+size,top+size))
    s.left=left+size-s.size
    s.top=top+size-s.size
  }else resize(mode,100*(mode==='x'?(e.clientX-box.left)/box.width:(e.clientY-box.top)/box.height))
}
function end(e){
  if(drag&&target.value&&e.type==='pointerup')replaceView(state.value,drag.id,target.value)
  drag=null
  target.value=''
}
function resize(axis,value){state.value[axis]=clamp(Math.round(value),20,80)}
function step(e,axis){
  const keys=axis==='x'?['ArrowLeft','ArrowRight']:['ArrowUp','ArrowDown']
  if(!keys.includes(e.key))return
  e.preventDefault()
  e.stopPropagation()
  resize(axis,state.value[axis]+(e.key===keys[0]?-5:5))
}
</script>
<template>
  <div ref="root" class="viewDeck" :data-layout="state.layout">
    <Teleport :to="toolbar||'body'" :disabled="!toolbar" defer>
      <span class="viewTools deckEntry" :class="{floating:!toolbar}">
        <Button variant="ghost" size="sm" type="button" aria-label="视图" :aria-expanded="menu==='layout'" @click="open($event,'layout')">
          <SvgIcon name="cards"/>视图<span class="chevron" aria-hidden="true"></span>
        </Button>
      </span>
    </Teleport>
    <div v-for="{id,label:title} in views" :key="id" v-show="visible.includes(id)" :data-deck-pane="id"
      class="deckPane" :class="{insetPane:pip===id,dropHere:target===id}" :style="rect(id)">
      <div class="deckBody"><slot :name="id" :visible="visible.includes(id)"/></div>
      <div class="deckHead viewTools">
        <Button variant="ghost" size="sm" type="button" class="deckTitle" :aria-expanded="menu===id" title="切换视图 · 双击放大或恢复 · 拖动交换"
          @pointerdown="start($event,'swap',id)" @pointermove="move" @pointerup="end" @pointercancel="end"
          @click="open($event,id)" @dblclick="zoom(id)">{{title}}<span class="chevron" aria-hidden="true"></span></Button>
        <div class="deckActions">
          <div class="specificTools"><slot :name="id+'-tools'" :visible="visible.includes(id)"/></div>
          <Button variant="ghost" size="icon-sm" v-if="state.ids.length>1" type="button" :title="focus===id?'恢复布局':'放大'+title" @click="zoom(id)">
            <SvgIcon :name="focus?'focus':'expand'"/>
          </Button>
        </div>
      </div>
      <template v-if="pip===id">
        <span class="pipSize" title="调整小窗大小" @pointerdown="start($event,'size')" @pointermove="move" @pointerup="end" @pointercancel="end"/>
        <span class="pipMove" title="移动小窗" @pointerdown="start($event,'move')" @pointermove="move" @pointerup="end" @pointercancel="end"/>
      </template>
    </div>
    <div v-for="[axis,x,y,length] in shape.bars" :key="axis" tabindex="0" role="separator" class="deckBar" :class="axis"
      :style="{left:x+'%',top:y+'%',[axis==='x'?'height':'width']:length+'%'}"
      :aria-label="label(visible[0])+(axis==='x'?'宽度':'高度')" :aria-orientation="axis==='x'?'vertical':'horizontal'"
      aria-valuemin="20" aria-valuemax="80" :aria-valuenow="state[axis]" title="拖动调整比例，双击复位"
      @pointerdown="start($event,axis)" @pointermove="move" @pointerup="end" @pointercancel="end"
      @dblclick="resize(axis,state.layout==='main'&&axis==='x'?60:50)" @keydown="step($event,axis)"/>
    <Teleport to="body">
      <div v-if="menu" ref="popup" class="deckPopup ws-menu" role="group" :aria-label="menu==='layout'?'视图设置':'切换视图'">
        <template v-if="menu==='layout'">
          <strong>布局</strong>
          <div class="presets">
            <template v-for="[key,text,n,path] in layouts" :key="key">
              <Button variant="ghost" size="sm" v-if="n<=views.length" type="button" :aria-pressed="state.layout===key&&!focus" @click="preset(key)">
                <svg aria-hidden="true" width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5"><rect x="3" y="4" width="18" height="16" rx="2"/><path :d="path"/></svg>
                {{text}}
              </Button>
            </template>
          </div>
          <strong>显示视图</strong>
          <label v-for="v in views" :key="v.id" :title="full&&!state.ids.includes(v.id)?'请先取消一个视图，或点击窗格标题切换':''">
            <input type="checkbox" :checked="state.ids.includes(v.id)" :disabled="state.ids.includes(v.id)?state.ids.length===1:full" @change="toggle(v.id)">{{v.label}}
          </label>
          <Button variant="ghost" size="sm" type="button" class="resetDeck" @click="reset()"><SvgIcon name="reset"/>恢复默认布局</Button>
        </template>
        <template v-else>
          <Button variant="ghost" size="sm" v-for="v in views" :key="v.id" type="button" :aria-pressed="menu===v.id" @click="select(v.id)">
            {{v.label}}<small>{{menu===v.id?'当前':state.ids.includes(v.id)?'交换':'切换'}}</small>
          </Button>
        </template>
      </div>
    </Teleport>
  </div>
</template>
<style scoped>
.viewDeck{position:relative;isolation:isolate;min-width:0;min-height:0;overflow:hidden;background:var(--view-bg)}
.deckPane,.deckBody{position:absolute;min-width:0;min-height:0;overflow:hidden}
.deckPane{background:var(--view-bg);container-type:inline-size;isolation:isolate}
.deckBody{inset:0;display:grid;grid-template:minmax(0,1fr)/minmax(0,1fr);z-index:0}
.deckHead{position:absolute;top:12px;left:12px;right:12px;z-index:2;display:flex;flex-wrap:wrap;align-items:flex-start;gap:6px;pointer-events:none}
.deckHead .deckTitle{color:var(--view-ink);background:var(--view-tool);border:1px solid transparent;padding:0 7px;font-weight:600;cursor:grab;touch-action:none;user-select:none}
.chevron{display:block;flex:none;width:12px;height:12px;color:var(--view-muted);background:currentColor;clip-path:polygon(8% 33%,18% 23%,50% 55%,82% 23%,92% 33%,50% 75%)}
.deckEntry:not(.floating) .chevron{color:currentColor}
button[aria-expanded=true]>.chevron{transform:rotate(180deg);color:currentColor}
.deckActions{display:flex;gap:5px;flex-wrap:wrap;margin-left:auto;justify-content:flex-end;align-items:center}
.specificTools{display:contents}
.deckHead button,.deckActions,.deckEntry{pointer-events:auto}
.deckEntry.floating{position:absolute;bottom:12px;left:12px;z-index:5}
.deckPane.dropHere:after{position:absolute;inset:0;content:'';background:#307ef22b;border:2px solid #7bb3ff;pointer-events:none;z-index:5}
.deckBar{position:absolute;z-index:3;display:grid;place-items:center;touch-action:none;user-select:none}
.deckBar.x{width:10px;transform:translateX(-50%);cursor:col-resize;background:linear-gradient(90deg,transparent 4px,var(--view-edge) 4px 6px,transparent 6px)}
.deckBar.y{height:10px;transform:translateY(-50%);cursor:row-resize;background:linear-gradient(transparent 4px,var(--view-edge) 4px 6px,transparent 6px)}
.deckBar:before,.pipMove:before{content:'';width:36px;height:4px;background:#697f99;border-radius:5px}
.deckBar.x:before{width:4px;height:36px}
.deckBar:is(:hover,:active,:focus-visible):before,.pipMove:hover:before{background:#82beff}
.insetPane{z-index:1;box-shadow:0 0 0 1px #8ba1bd99,0 6px 24px #0007;border-radius:10px}
.pipSize,.pipMove{position:absolute;z-index:4;touch-action:none}
.pipSize{inset:0 auto auto 0;width:18px;height:18px;cursor:nwse-resize;background:linear-gradient(135deg,#a6cfff 45%,transparent 46%)}
.pipMove{left:25%;bottom:0;width:50%;height:20px;display:grid;place-items:center;cursor:move}
.deckPopup{padding:8px;border-radius:12px;position:fixed;z-index:11000;min-width:176px}
.deckPopup strong{display:block;margin:6px 8px;color:var(--muted);font-size:12px}
.deckPopup small{margin-left:auto;font-size:12px;color:var(--muted)}
.presets{display:grid;grid-template-columns:repeat(3,74px);gap:4px;margin-bottom:12px}
.presets:has(>button:nth-child(4):last-child){grid-template-columns:repeat(4,60px)}
.presets button{flex-direction:column;font-size:12px;gap:3px;padding:6px;border:1px solid var(--edge)}
.deckPopup .resetDeck{color:var(--accent,var(--brand));border-top:1px solid var(--edge);margin-top:5px;border-radius:0 0 6px 6px}
@container (max-width:480px){
 .deckHead{top:7px;left:7px;right:7px;gap:4px}
 .deckHead .deckActions{gap:3px}
 .deckHead :deep(button){min-width:27px!important;height:28px!important}
 .deckHead .deckTitle{padding:0 4px;font-size:12px;gap:4px}
}
@container (max-width:260px){
 .insetPane .specificTools{display:none}
 .deckHead .deckTitle{gap:2px}
}
@container (max-width:160px){
 .deckHead{top:4px;left:5px;right:4px}
 .deckHead :deep(button){min-width:23px!important;height:24px!important}
 .deckHead .deckTitle{font-size:11px;padding:0 2px}
}
</style>
