<script setup>
import {computed,nextTick,ref,watch} from 'vue'
import {useSelectionKeys} from './useSelectionKeys.js'
import SelectionBar from './SelectionBar.vue'
import HeadingForm from './HeadingForm.vue'
import {ArrowLeft,Check,MapPin,Plus,Search,Trash2,LocateFixed,Route,ListChecks} from '@lucide/vue'
import Button from '../../shared/ui/Button.vue'

const props=defineProps({points:Array,routes:Array,disabled:Boolean,contains:Function})
const emit=defineEmits(['save','trash','use','pick','clear','compose','trashMany','updateMany'])
const query=ref(''),draft=ref(null),deleting=ref(false)
const filtered=computed(()=>props.points.filter(p=>p.name.toLowerCase().includes(query.value.trim().toLowerCase())))
const used=computed(()=>draft.value?.id?props.routes.filter(r=>r.stops.some(s=>s.pointId===draft.value.id)):[])
const original=computed(()=>props.points.find(p=>p.id===draft.value?.id))
const validPosition=p=>Number.isFinite(p.x)&&Number.isFinite(p.y)
const outside=computed(()=>draft.value&&validPosition(draft.value)&&props.contains&&!props.contains([draft.value.x,draft.value.y]))
const valid=computed(()=>{
 const p=draft.value
 return p&&p.name.trim()&&validPosition(p)&&!outside.value&&
   (p.yaw===null||Number.isFinite(p.yaw)&&Math.abs(p.yaw)<=180)
})
const root=ref(),search=ref(),searching=ref(false)
function toggleSearch(){
 searching.value=!searching.value
 query.value=''
 if(searching.value)nextTick(()=>search.value?.focus())
}

// Overlay positions are indices in the visible list. Keep selection and unsaved edits by point ID.
const picked=ref(null),changes=ref(new Map()),heading=ref(false),angle=ref(0)
const rows=computed(()=>filtered.value.map(p=>changes.value.get(p.id)??p))
const selectedIds=computed(()=>rows.value.filter(p=>picked.value?.has(p.id)).map(p=>p.id))
const selection=computed(()=>picked.value&&new Set(rows.value.flatMap((p,i)=>picked.value.has(p.id)?[i]:[])))
const referenced=computed(()=>{
 const ids=changes.value.size?changes.value:picked.value
 return ids?props.routes.filter(r=>r.stops.some(s=>ids.has(s.pointId))):[]
})
const changed=computed(()=>[...changes.value.values()])
const blocked=computed(()=>props.disabled||!!draft.value||deleting.value||heading.value)
function selectMany(indices){
 if(blocked.value)return
 picked.value=new Set([...indices].map(i=>rows.value[i]?.id).filter(Boolean))
}
function toggle(i){
 if(blocked.value||!rows.value[i])return
 const id=rows.value[i].id
 picked.value??=new Set()
 if(picked.value.has(id))picked.value.delete(id)
 else picked.value.add(id)
}
function exitBatch(){
 if(blocked.value||changes.value.size)return
 picked.value=null
}
function applyChanges(patch){
 if(props.disabled||!selection.value)return
 const visible=rows.value
 for(const i of selection.value){
  const original=filtered.value[i]
  const {id,x,y,yaw,name}=visible[i]
  const point={id,x,y,yaw,name,...patch(i)}
  if(point.x===original.x&&point.y===original.y&&point.yaw===original.yaw)changes.value.delete(id)
  else changes.value.set(id,point)
 }
 heading.value=false
}
function startHeading(){
 angle.value=rows.value[selection.value.values().next().value]?.yaw??0
 heading.value=true
}
const batch=computed(()=>blocked.value||!rows.value.length?null:{
 ids:selection.value,select:selectMany,toggle,exit:exitBatch,
 move:positions=>applyChanges(i=>positions.get(i))
})
function choose(i,event){
 if(picked.value||event.shiftKey)toggle(i)
 else edit(rows.value[i])
}
function resetBatch(){
 changes.value.clear()
 picked.value=null
 heading.value=deleting.value=false
}
watch(()=>props.points,()=>{if(!filtered.value.length&&!changes.value.size)resetBatch()})
useSelectionKeys(root,batch,()=>rows.value.length)
const displayed=computed(()=>draft.value?(validPosition(draft.value)?[draft.value]:[]):rows.value)
const markers=computed(()=>displayed.value.map(p=>[p.x,p.y,Number.isFinite(p.yaw)?p.yaw:null]))
function close(){
 draft.value=null
 deleting.value=false
 emit('clear')
}
function edit(point){
 if(props.disabled||draft.value||picked.value)return
 emit('clear')
 draft.value=point?{id:point.id,name:point.name,x:point.x,y:point.y,yaw:point.yaw??null}:{name:'',x:'',y:'',yaw:null}
 emit('pick')
}
function pick(x,y,yaw,dismiss){
 if(props.disabled||deleting.value||picked.value)return
 if(draft.value?.id&&yaw==null){dismiss();return}
 if(!draft.value)edit()
 Object.assign(draft.value,{x,y})
 if(yaw!=null)draft.value.yaw=yaw
}
function select(i){
 if(picked.value)toggle(i)
 else if(!draft.value&&filtered.value[i])edit(filtered.value[i])
}
function move(i,patch){
 if(props.disabled||deleting.value||picked.value)return
 select(i)
 if(draft.value)Object.assign(draft.value,patch)
}
function saved(){resetBatch();query.value='';close()}
defineExpose({batch,selected:computed(()=>draft.value&&validPosition(draft.value)?0:-1),markers,select,pick,move,saved,placing:computed(()=>!!draft.value&&!draft.value.id&&!validPosition(draft.value)),editing:computed(()=>!!draft.value||changes.value.size>0)})
</script>
<template>
 <div ref="root" class="pointLibrary">
  <template v-if="!draft">
   <div v-if="!picked" class="tools">
    <span>共 {{points.length}} 个</span>
    <Button size="icon-sm" variant="ghost" aria-label="搜索点位" title="搜索点位" :aria-pressed="searching" @click="toggleSearch"><Search/></Button>
    <Button size="sm" variant="ghost" :disabled="disabled||!rows.length" title="多选 · Shift 拖动框选" @click="selectMany([])"><ListChecks/>多选</Button>
    <Button size="icon-sm" variant="ghost" aria-label="新建点位" title="新建点位" :disabled="disabled" @click="edit()"><Plus/></Button>
   </div>
   <SelectionBar v-else label="点位" :count="selection.size" :total="rows.length" :disabled="blocked"
     :dirty="!!changes.size" @all="selectMany($event?rows.keys():[])" @done="resetBatch"/>
   <input v-if="searching&&!picked" ref="search" v-model="query" type="search" placeholder="搜索点位" aria-label="搜索点位" @keydown.esc="toggleSearch"/>
   <div class="rows">
    <p v-if="!rows.length">{{query?'未找到点位':'暂无点位'}}</p>
    <div v-for="(p,i) in rows" :key="p.id" class="entry" :class="{chosen:selection?.has(i)}">
     <input v-if="picked" type="checkbox" :disabled="blocked" :aria-label="'选择点位：'+p.name" :checked="selection.has(i)" @change="toggle(i)"/>
     <button class="point" :disabled="blocked" :title="p.name" @click="choose(i,$event)">
      <span>{{i+1}}</span><b>{{p.name}}</b>
     </button>
     <Button v-if="!picked" size="icon-sm" variant="ghost" :disabled="disabled" title="前往此点"
       :aria-label="'前往此点：'+p.name" @click="emit('use',p.id)"><LocateFixed/></Button>
    </div>
   </div>
   <footer v-if="picked">
    <HeadingForm v-if="heading" :initial="angle" @apply="yaw=>applyChanges(()=>({yaw}))" @cancel="heading=false"/>
    <template v-else-if="deleting">
     <p>将这 {{selectedIds.length}} 个点位移入回收站？</p>
     <div class="actions">
      <Button variant="ghost" size="sm" :disabled="disabled" @click="deleting=false">取消</Button>
      <Button variant="destructive" size="sm" :disabled="disabled||!!referenced.length" @click="emit('trashMany',selectedIds)">移入回收站</Button>
     </div>
    </template>
    <template v-else>
     <p v-if="referenced.length&&changes.size" class="references"><Route/>更新将影响{{referenced.map(r=>'「'+r.name+'」').join('、')}}</p>
     <div class="actions">
      <Button size="sm" variant="outline" :disabled="disabled||!selection.size" @click="startHeading">统一朝向</Button>
      <Button v-if="changes.size" size="sm" :disabled="disabled" @click="emit('updateMany',changed)">保存修改 ({{changes.size}})</Button>
      <template v-else>
       <Button size="sm" variant="outline" :disabled="disabled||selection.size<2" @click="emit('compose',selectedIds)">创建路线</Button>
       <Button size="icon-sm" variant="ghost" class="trash" :title="referenced.length?'请先从引用路线中移除点位':'移入回收站'"
         aria-label="删除所选点位" :disabled="disabled||!selection.size||!!referenced.length" @click="deleting=true"><Trash2/></Button>
      </template>
     </div>
    </template>
   </footer>
  </template>
  <form v-else @submit.prevent="valid&&!disabled&&!deleting&&emit('save',{...draft,name:draft.name.trim()})">
   <div class="tools">
    <Button variant="ghost" size="icon-sm" type="button" aria-label="返回点位库" :disabled="disabled" @click="close"><ArrowLeft/></Button>
    <strong>{{draft.id?'编辑点位':'新建点位'}}</strong>
   </div>
   <fieldset :disabled="disabled||deleting">
    <label>名称<input v-model="draft.name" maxlength="40" placeholder="点位名称" required/></label>
    <div class="coords">
     <label v-for="axis in ['x','y']" :key="axis">{{axis.toUpperCase()}} (m)
      <input v-model.number="draft[axis]" type="number" step="any" required placeholder="—"/>
     </label>
    </div>
    <p v-if="!validPosition(draft)"><MapPin/>在地图上选点</p>
    <p v-else-if="outside" role="alert">点位超出地图范围</p>
    <div class="angles">
     <button type="button" :aria-pressed="draft.yaw===null" @click="draft.yaw=null">自由朝向</button>
     <button type="button" :aria-pressed="draft.yaw!==null" @click="draft.yaw??=0">指定朝向</button>
    </div>
    <label v-if="draft.yaw!==null">角度 (°)<input type="number" min="-180" max="180" step="any" v-model.number="draft.yaw" required/></label>
   </fieldset>
   <p v-if="used.length" class="references"><Route/>更新将影响{{used.map(r=>'「'+r.name+'」').join('、')}}</p>
   <template v-if="deleting">
    <p>将「{{original?.name}}」移入回收站？</p>
    <div class="actions">
     <Button type="button" variant="ghost" :disabled="disabled" @click="deleting=false">取消</Button>
     <Button type="button" variant="destructive" :disabled="disabled" @click="emit('trash',draft.id)">移入回收站</Button>
    </div>
   </template>
   <div v-else class="actions">
    <Button v-if="draft.id" type="button" variant="ghost" size="icon-sm" class="trash" aria-label="删除点位"
      :disabled="disabled||!!used.length" :title="used.length?'请先从引用路线中移除此点':'删除点位'" @click="deleting=true"><Trash2/></Button>
    <Button type="button" variant="ghost" :disabled="disabled" @click="close">取消</Button>
    <Button type="submit" :disabled="disabled||!valid"><Check/>保存</Button>
   </div>
  </form>
 </div>
</template>
<style scoped>
.navigationPanel .pointLibrary{font-size:15px;min-width:0;display:flex;flex:1 0 auto;flex-direction:column;gap:12px}
.rows{position:relative;flex:1 1 0;min-height:100px;overflow:auto;scrollbar-width:thin}
.tools strong,.tools span{margin-right:auto}
.tools span{font-size:14px;font-weight:400;color:var(--muted)}
.pointLibrary input[type=checkbox]{width:16px;height:16px;accent-color:var(--accent);margin:0 0 0 6px}
.pointLibrary .entry.chosen{background:var(--tint)}
footer .actions{justify-content:flex-start;flex-wrap:wrap;margin-top:8px}
footer .actions .trash{margin-left:auto;margin-right:0}
footer label{display:grid;gap:6px}
.tools,.entry,.actions,.coords,.tools label,.point,p{display:flex;align-items:center;gap:10px}
.tools{gap:6px}
form .tools{margin-bottom:14px}
.tools strong{font-size:16px}
.entry{padding:5px 6px;border-radius:9px}
.entry:hover{background:var(--field)}
.entry button,.angles button{color:var(--ink);background:transparent;border:0;cursor:pointer}
.point{min-width:0;flex:1;min-height:38px;text-align:left;padding:0 4px}
.point span{width:26px;line-height:26px;flex:none;text-align:center;border-radius:50%;background:var(--tint);color:var(--accent);font-size:14px}
.point b{font-weight:500;overflow:hidden;white-space:nowrap;text-overflow:ellipsis}
.entry button:not(.point){color:var(--accent)}
fieldset{border:0;min-width:0;padding:0;margin:0;display:grid;gap:18px}
fieldset label{display:grid;gap:7px;min-width:0;flex:1;color:var(--muted)}
.pointLibrary input{background:var(--field);color:var(--ink);padding:0 8px;border:1px solid var(--edge);border-radius:7px;width:100%;min-width:0;height:38px;font-size:15px;font-variant-numeric:tabular-nums}
.angles{display:grid;grid-template-columns:1fr 1fr;padding:4px;background:var(--surface);border-radius:9px}
.angles button{height:34px;border-radius:6px;font-size:14px}
.pointLibrary .angles button[aria-pressed=true]{background:var(--field);color:var(--accent)}
p{color:var(--muted);font-size:14px;overflow-wrap:anywhere}
p[role=alert],.references{color:var(--warning)}
.actions{justify-content:flex-end;margin-top:22px}
.trash{color:var(--danger);margin-right:auto}
</style>
