<script setup>
import {computed,ref,watch} from 'vue'
import {useSelectionKeys} from './useSelectionKeys.js'
import SelectionBar from './SelectionBar.vue'
import HeadingForm from './HeadingForm.vue'
import {ListChecks,Trash2} from '@lucide/vue'
import Button from '../../shared/ui/Button.vue'
import Input from '../../shared/ui/Input.vue'
import PatrolStops from './PatrolStops.vue'
import {asStop,poseOf,fromStop,samePose} from './routeModel.js'

const props=defineProps({seed:Object,byId:Map,onboard:Boolean,locked:Boolean,canSave:Boolean,notice:String})
const emit=defineEmits(['back','use','write','orient','clear'])
const places=ref(props.seed.points.map(p=>({...p})))
const selected=ref(-1),ids=ref(null),sorting=ref(null)
const title=props.seed.name||'',name=ref(''),angle=ref(0)
const form=ref(''),dialog=ref(),board=ref()
const names=computed(()=>places.value.map(p=>props.byId.get(p.pointId)?.name||''))
const markers=computed(()=>(sorting.value??places.value).map(p=>[p.x,p.y,p.yaw]))
const chosen=computed(()=>places.value.filter((_,i)=>ids.value?.has(i)))
const valid=computed(()=>places.value.length>=2&&places.value.every(p=>[p.x,p.y].every(Number.isFinite)))
function select(i){selected.value=selected.value===i?-1:i}
function append(p){
  if(props.locked||ids.value)return
  places.value.push(p)
  selected.value=places.value.length-1
}
const action=props.onboard?'arrive':'dwell'
function pick(x,y,yaw){append({x,y,yaw,action})}
function reference(id){
  if(props.byId.has(id))append(fromStop({pointId:id,action},props.byId))
}
function addReference(e){
  reference(e.target.value)
  e.target.value=''
}
function move(i,patch){
  const old=places.value[i]
  if(!old||props.locked)return
  const next={...old,...patch}
  // A local adjustment creates a temporary stop. The library is only edited in Points.
  if(!samePose(old,next))delete next.pointId
  places.value[i]=next
  if(!ids.value)selected.value=i
}
function selectMany(indices){
  if(props.locked)return
  ids.value=new Set(indices)
  selected.value=-1
}
function toggle(i){
  const next=new Set(ids.value??(selected.value<0?[]:[selected.value]))
  if(next.has(i))next.delete(i)
  else next.add(i)
  selectMany(next)
}
function leaveBatch(){ids.value=null}
function selectAll(all){selectMany(all?places.value.keys():[])}
function removeSelected(){
  places.value=places.value.filter((_,i)=>!ids.value.has(i))
  leaveBatch()
}
const batch=computed(()=>props.locked?null:{
  ids:ids.value,toggle,select:selectMany,exit:leaveBatch,
  move:positions=>positions.forEach((patch,i)=>move(i,patch))
})
useSelectionKeys(board,batch,()=>places.value.length)
function edit(kind){
  emit('clear')
  name.value=kind==='route'?title:''
  form.value=kind
}
watch(form,kind=>{
  if(kind)dialog.value.showModal()
  else dialog.value.close()
},{flush:'post'})
function setHeading(yaw){
  if(yaw!==null&&(!Number.isFinite(yaw)||Math.abs(yaw)>180))return
  ids.value.forEach(i=>move(i,{yaw}))
  form.value=''
}
function save(replace){
  const text=name.value.trim()
  if(props.locked||!text)return
  const kind=form.value
  const list=kind==='point'?[places.value[selected.value]]:kind==='route'?places.value:chosen.value
  if(kind==='point'||kind==='points'){
    const entries=list.map((p,i)=>({...poseOf(p),name:kind==='point'?text:text+' · '+(i+1)}))
    emit('write','points',entries,saved=>{
      list.forEach((p,i)=>{p.pointId=saved[i].id})
      form.value=''
      leaveBatch()
    })
    return
  }
  const entry={name:text,loops:props.seed.routeLoops||1,stops:list.map(p=>asStop(p,props.byId))}
  if(replace)entry.id=props.seed.id
  emit('write','route',entry,saved=>{
    form.value=''
    if(kind==='subset')leaveBatch()
    else emit('back',saved)
  })
}
defineExpose({markers,selected,batch,select,pick,move,editing:true,placing:computed(()=>!ids.value)})
</script>

<template>
  <div role="region" class="navSetup routeEditor" ref="board" aria-label="路线编辑">
    <div class="libraryBar">
      <strong>{{title||'新建路线'}}</strong>
      <Button variant="ghost" size="sm" aria-label="取消编辑" :disabled="locked" @click="emit('back')">取消</Button>
    </div>
    <SelectionBar v-if="ids" :count="ids.size" :total="places.length" :disabled="locked"
      label="站点" @all="selectAll" @done="leaveBatch"/>
    <div class="libraryBar" v-else>
      <select aria-label="引用点位" :disabled="locked||!byId.size" @change="addReference">
        <option value="">引用点位</option>
        <option v-for="[id,p] in byId" :key="id" :value="id">{{p.name}}</option>
      </select>
      <Button size="sm" variant="ghost" :disabled="locked||!places.length" title="Shift 拖动框选" @click="selectMany([])"><ListChecks/>多选</Button>
    </div>
    <PatrolStops :batch="batch" v-model:selected="selected" :points="places" :coordinates="onboard"
      :names="names" :locked="locked" :can-save="canSave" :actions="onboard"
      @save="edit('point')" @orient="emit('orient')" @edit="(i,k,v)=>move(i,{[k]:v})"
      @sort-preview="sorting=$event" @change="places=$event"/>
    <div v-if="ids" class="batchActions">
      <Button size="sm" variant="outline" :disabled="!ids.size||locked" @click="angle=chosen[0].yaw??0;edit('heading')">统一朝向</Button>
      <Button size="sm" variant="outline" :disabled="!canSave||!ids.size||locked" @click="edit('points')">存为点位</Button>
      <Button size="sm" variant="outline" :disabled="!canSave||ids.size<2||locked" @click="edit('subset')">生成路线</Button>
      <Button size="icon-sm" variant="ghost" title="从路线移除" aria-label="从路线移除" :disabled="!ids.size||locked" @click="removeSelected"><Trash2/></Button>
    </div>
    <footer v-else>
      <Button variant="outline" v-if="canSave" id="nameRoute" :disabled="locked||!valid" @click="edit('route')">保存路线</Button>
      <Button :disabled="locked||!valid" @click="emit('use',places)">用于任务</Button>
    </footer>
    <dialog ref="dialog" class="taskDialog" @cancel="form=''" @click.self="form=''">
      <HeadingForm v-if="form==='heading'" :initial="angle" @apply="setHeading" @cancel="form=''"/>
      <form v-else-if="form" class="patrolNaming" @submit.prevent="save(false)">
        <strong>{{form==='route'||form==='subset'?'保存路线':'存入点位库'}}</strong>
        <Input autofocus id="patrolName" :aria-label="form==='points'?'点位名前缀':form==='point'?'巡检点名称':'路线名称'" v-model="name" :maxlength="form==='points'?67:80"
               :placeholder="form==='points'?'点位名前缀':form==='point'?'输入巡检点名称':'输入路线名称'" :disabled="locked" autocomplete="off"/>
        <small v-if="form==='points'">{{name.trim()||'点位'}} · 1 … 共 {{ids?.size}} 个</small>
        <span v-if="notice" role="alert">{{notice}}</span>
        <div>
          <Button size="sm" type="submit" class="navPrimary" :disabled="locked||!name.trim()">{{seed.id&&form==='route'?'另存':'保存'}}</Button>
          <Button size="sm" variant="outline" type="button" v-if="seed.id&&form==='route'" :disabled="locked||!name.trim()" @click="save(true)">更新路线</Button>
          <Button size="sm" variant="ghost" type="button" @click="form=''">取消</Button>
        </div>
      </form>
    </dialog>
  </div>
</template>

<style scoped>
.libraryBar,footer{display:flex;align-items:center;gap:8px}
.libraryBar strong{flex:1;overflow:hidden;white-space:nowrap;text-overflow:ellipsis;font-size:16px}
.libraryBar select{flex:1;min-width:0;background:var(--field);color:var(--ink);border:1px solid var(--edge);border-radius:8px;height:36px;padding:0 9px;font:inherit}
footer button{flex:1}
.batchActions{display:flex;align-items:center;flex-wrap:wrap;gap:5px}
.batchActions button{flex:auto;padding:0 7px}
.batchActions button:last-child{color:var(--danger);flex:none}
</style>
