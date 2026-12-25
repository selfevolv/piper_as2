<script setup>
import {computed,nextTick,ref} from 'vue'
import {ChevronLeft,Ellipsis,Pencil,Plus,Route,Search} from '@lucide/vue'
import Button from '../../shared/ui/Button.vue'
import PatrolStops from './PatrolStops.vue'
import {fromStop} from './routeModel.js'
import {actions} from './patrol.js'

const props=defineProps({routes:Array,points:Map,current:String,onboard:Boolean,disabled:Boolean})
const emit=defineEmits(['edit','trash','use'])
const query=ref(''),searching=ref(false),searchBox=ref()
const opened=ref(''),hovered=ref(''),selected=ref(-1),highlight=ref(-1)
const rows=ref()
let scrollTop=0
const menu=ref(),target=ref(),deleting=ref(false)
const route=computed(()=>props.routes.find(r=>r.id===opened.value))
const label=(stop,i)=>stop.temporary?'临时站 '+(i+1):props.points.get(stop.pointId)?.name??'点位不可用'
const summary=r=>r.stops.map(label).join(' → ')
const filtered=computed(()=>{
  const term=query.value.trim().toLowerCase()
  return props.routes.filter(r=>!term||[r.name,...r.stops.map(label)].some(name=>name.toLowerCase().includes(term)))
})
const preview=computed(()=>{
  const stops=route.value?.stops??filtered.value.find(r=>r.id===hovered.value)?.stops??[]
  const places=stops.map(s=>fromStop(s,props.points))
  return {
    markers:places.every(Boolean)?places.map(p=>[p.x,p.y,p.yaw]):[],
    selected:highlight.value>=0?highlight.value:selected.value
  }
})
function open(id){
  if(rows.value)scrollTop=rows.value.scrollTop
  opened.value=id
  if(!id)nextTick(()=>{if(rows.value)rows.value.scrollTop=scrollTop})
  hovered.value=''
  selected.value=highlight.value=-1
}
defineExpose({preview,saved:open})
function edit(r,copy=false){
  menu.value?.hidePopover()
  emit('edit',r,copy)
}
function toggleSearch(){
  searching.value=!searching.value
  query.value=''
  if(searching.value)nextTick(()=>searchBox.value.focus())
}
function showMenu(event,r){
  target.value=r
  deleting.value=false
  const rect=event.currentTarget.getBoundingClientRect()
  menu.value.showPopover()
  const el=menu.value
  el.style.left=Math.max(4,rect.right-el.offsetWidth)+'px'
  el.style.top=Math.max(4,Math.min(rect.bottom+4,innerHeight-el.offsetHeight-6))+'px'
  el.querySelector('button')?.focus({preventScroll:true})
}
</script>

<template>
  <div role="region" class="routeLibrary" aria-label="巡检路线库">
    <template v-if="!route">
      <div class="libraryBar">
        <small>共 {{routes.length}} 条</small>
        <Button variant="ghost" size="icon-sm" aria-label="搜索路线" :aria-pressed="searching" @click="toggleSearch"><Search/></Button>
        <Button variant="ghost" size="icon-sm" aria-label="新建路线" :disabled="disabled" @click="edit()"><Plus/></Button>
      </div>
      <input v-if="searching" ref="searchBox" v-model="query" type="search" placeholder="搜索路线或站点" aria-label="搜索路线或站点" @keydown.esc="toggleSearch">
      <div ref="rows" class="rows">
        <div v-for="r in filtered" :key="r.id" class="entry" :class="{current:current===r.id}"
          @mouseenter="hovered=r.id" @mouseleave="hovered=''">
          <button class="browse" :aria-current="current===r.id" @click="open(r.id)" @focus="hovered=r.id" @blur="hovered=''">
            <Route/>
            <span>
              <b :title="summary(r)">{{r.name}}</b>
              <small>{{r.stops.length}} 站</small>
            </span>
          </button>
          <Button variant="ghost" size="icon-sm" :aria-label="r.name+'的更多操作'" :disabled="disabled" @click="showMenu($event,r)"><Ellipsis/></Button>
        </div>
        <p v-if="!filtered.length&&!disabled">{{routes.length?'没有匹配的路线':'暂无路线'}}</p>
      </div>
    </template>
    <template v-else>
      <div class="libraryBar">
        <Button variant="ghost" size="icon-sm" aria-label="返回路线库" @click="open('')"><ChevronLeft/></Button>
        <strong>{{route.name}}</strong>
        <Button variant="ghost" size="icon-sm" aria-label="编辑路线" :disabled="disabled" @click="edit(route)"><Pencil/></Button>
        <Button variant="ghost" size="icon-sm" aria-label="更多路线操作" :disabled="disabled" @click="showMenu($event,route)"><Ellipsis/></Button>
      </div>
      <PatrolStops catalog readonly v-model:selected="selected" :points="route.stops" :names="route.stops.map(label)"
        :locked="disabled" @highlight="highlight=$event">
        <template #tools="{point}">
          <small v-if="onboard&&point.action!=='arrive'">{{actions[point.action]}}</small>
        </template>
      </PatrolStops>
      <footer>
        <Button :disabled="disabled" @click="emit('use',route)">用于任务</Button>
      </footer>
    </template>
    <div ref="menu" popover="auto" class="routeActions ws-menu">
      <template v-if="deleting">
        <div class="deleteName">{{target.name}}</div>
        <button class="remove" @click="menu.hidePopover();emit('trash',target.id)">确认移至回收站</button>
        <button @click="menu.hidePopover()">取消</button>
      </template>
      <template v-else>
        <button @click="edit(target)">编辑路线</button>
        <button @click="edit(target,true)">创建副本</button>
        <button class="remove" @click="deleting=true">删除路线</button>
      </template>
    </div>
  </div>
</template>

<style scoped>
.navigationPanel .routeLibrary{display:flex;flex:1 0 auto;flex-direction:column;gap:12px;font-size:14px;min-width:0}
.libraryBar,.entry,.browse{display:flex;align-items:center;gap:6px;min-width:0}
.libraryBar{justify-content:space-between}
.libraryBar strong{font-size:16px;font-weight:600;margin-right:auto;overflow-wrap:anywhere}
small,p{font-size:12px;font-weight:400;color:var(--muted);font-variant-numeric:tabular-nums;white-space:nowrap}
.libraryBar>small{margin-right:auto;font-size:14px}
.rows,.patrolEditor{position:relative;flex:1 1 0;min-height:100px}
.rows{overflow:auto;scrollbar-width:thin}
.entry{padding-right:4px;border-radius:9px;color:var(--muted)}
.entry:hover,.entry:focus-within{background:var(--field)}
.entry.current{background:var(--tint)}
.browse{flex:1;align-items:center;gap:10px;padding:13px 0 13px 9px;background:none;border:0;text-align:left;color:var(--ink);cursor:pointer}
.browse svg{width:17px;height:17px;margin-top:2px;flex:none;color:var(--accent)}
.browse span{display:flex;align-items:center;gap:10px;flex:1;min-width:0}
.browse span small{flex:none;margin-left:auto;font-size:14px}
.browse b,.browse small{overflow:hidden;white-space:nowrap;text-overflow:ellipsis}
.browse b{font-size:15px;font-weight:550}
input{height:34px;min-width:0;border:1px solid var(--edge);border-radius:7px;background:var(--field);color:var(--ink);padding:0 8px;font:inherit}
footer{display:grid;gap:8px;border-top:1px solid var(--edge);padding-top:12px}
footer button{background:var(--brand);color:white}
.deleteName{padding:6px 10px;color:var(--muted);max-width:210px;overflow-wrap:anywhere}
.routeActions{position:fixed;inset:auto;margin:0;min-width:150px}
</style>
