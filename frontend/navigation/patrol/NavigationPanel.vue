<script setup>
import {computed,inject,nextTick,ref,shallowRef,toRef,watch} from 'vue'
import {Ellipsis} from '@lucide/vue'
import Button from '../../shared/ui/Button.vue'
import PointLibrary from './PointLibrary.vue'
import RouteLibrary from './RouteLibrary.vue'
import RouteEditor from './RouteEditor.vue'
import TaskSetup from './TaskSetup.vue'
import {fromStop,matchesRoute,poseOf} from './routeModel.js'
import {bindingKey} from './patrolStore.js'
import {usePatrolCatalog} from './usePatrolCatalog.js'
import {captureExecution} from '../mission/executionSnapshot.js'

const props=defineProps({
  contains:Function,teaching:String,
  onboard:Boolean, unavailable:Boolean, binding:Object, points:{type:Array,default:()=>[]}, patrol:Boolean,
  locked:Boolean, executing:Boolean, manual:Boolean, review:Boolean,
  route:Object,snapshot:Object
})
const emit=defineEmits(['mode','apply','route','edit','change','orient','pick','catalogChange'])
const selectedStation=defineModel('selected',{default:-1})
const loops=defineModel('loops',{default:1})
const bench=inject('bench',null)
const key=computed(()=>bench?bindingKey(props.binding):'')
const tab=ref('任务'),pointView=ref(null),routeView=ref(null),editor=ref(null),more=ref(null)
const seed=shallowRef(null),routeId=ref(''),returnTab=ref('任务')
const {store,points,byId,routes,busy,notice,write,trash,refresh}=usePatrolCatalog(
  key,toRef(props,'binding'),(before,after)=>emit('catalogChange',before,after))
const locked=computed(()=>busy.value||props.locked||props.executing||props.manual||props.review)
const setupVisible=computed(()=>!props.executing&&!props.manual&&!props.review)
const available=computed(()=>setupVisible.value&&!props.unavailable)
const canBrowse=computed(()=>!!key.value&&available.value)
const library=computed(()=>editor.value??pointView.value)
const routeMatch=computed(()=>{
  const route=routes.value.find(r=>r.id===routeId.value)
  return props.patrol&&matchesRoute(route,props.points,byId.value)?route:null
})
const names=computed(()=>props.points.map(p=>byId.value.get(p.pointId)?.name||''))
const readOnlyRoute=computed(()=>tab.value==='任务'&&props.patrol&&props.points.length>0)
const browsingRoutes=computed(()=>tab.value==='路线'&&!seed.value)
const targeting=ref(false)
function setMode(multi){
  emit('mode',multi)
  if(!multi)nextTick(()=>{targeting.value=true})
}
watch([tab,key,()=>props.patrol,()=>props.points],()=>{targeting.value=false})
const picking=computed(()=>!locked.value&&available.value&&(library.value?library.value.placing:
  tab.value==='任务'&&(targeting.value||!props.points.length)))
watch(routeMatch,r=>emit('route',r))
watch(key,()=>{seed.value=null;tab.value='任务';routeId.value=props.route?.id||''},{immediate:true})
watch(available,ok=>{if(!ok){tab.value='任务';seed.value=null}})
function openTab(value){
  if(tab.value===value||pointView.value?.editing||busy.value)return
  notice.value=''
  tab.value=value
  if(value!=='任务'&&!props.onboard)emit('pick')
}
function clearRoute(){
  if(locked.value)return
  routeId.value=''
  selectedStation.value=-1
  emit('change',[])
}
function usePoint(id){
  const point=byId.value.get(id)
  if(locked.value||!point)return
  emit('apply',{patrol:false,points:[{...poseOf(point),pointId:id}],loops:loops.value})
  tab.value='任务'
}
function resolve(route){
  const list=route.stops.map(s=>fromStop(s,byId.value))
  if(list.every(Boolean))return list
  notice.value='路线包含不可用的点位，请刷新后重试。'
}
function applyRoute(list,route,cycles){
  if(locked.value||!list)return
  routeId.value=route?.id||''
  emit('apply',{patrol:true,points:list.map(p=>({...p})),loops:cycles})
  seed.value=null
  tab.value='任务'
}
function useRoute(r){applyRoute(resolve(r),r,r.loops)}
function startDraft(list=[],route=null,copy=false,cycles=1){
  if(locked.value||!available.value)return
  returnTab.value=tab.value
  seed.value={points:list,id:copy?undefined:route?.id,loops:cycles,routeLoops:route?.loops,
    name:copy?route.name.slice(0,77)+' 副本':route?.name}
  tab.value='路线'
  notice.value=''
  emit('pick')
}
function editRoute(r,copy){
  const list=r?resolve(r):[]
  if(list)startDraft(list,r,copy,r?.loops)
}
function compose(ids){
  startDraft(ids.map(pointId=>fromStop({pointId,action:props.onboard?'arrive':'dwell'},byId.value)))
}
function startAt(x,y,yaw){startDraft([{x,y,yaw,action:props.onboard?'arrive':'dwell'}])}
function finishDraft(saved){
  const origin=returnTab.value
  seed.value=null
  notice.value=''
  tab.value=origin
  if(!saved)return
  if(origin==='任务')applyRoute(resolve(saved),saved,loops.value)
  else{
    tab.value='路线'
    nextTick(()=>routeView.value?.saved(saved.id))
  }
}
function useDraft(list){
  const source=routes.value.find(r=>r.id===seed.value.id)
  applyRoute(list,matchesRoute(source,list,byId.value)?source:null,seed.value.loops)
}
function savedPoints(){pointView.value?.saved()}
function removePoints(ids){trash('point',ids,savedPoints)}
function capture(){
  return captureExecution(props.binding,routeMatch.value,props.points,props.patrol?loops.value:1,points.value)
}
defineExpose({library,browsingRoutes,readOnlyRoute,picking,capture,startAt,
  editingRoute:computed(()=>!!seed.value),saving:busy,
  batch:computed(()=>library.value?.batch),routePreview:computed(()=>routeView.value?.preview)})
const requested=computed(()=>{
  // A data-library link can only fill an idle editor. It never starts a worker or task.
  if(!bench||bench.active!=='map')return ''
  const params=new URLSearchParams(bench.navigationQuery||'')
  return params.has('patrolRoute')?'route:'+params.get('patrolRoute'):
    params.has('patrolPoint')?'point:'+params.get('patrolPoint'):''
})
let opened=''
watch([requested,store,locked],([req,data,block])=>{
  if(!req||!data){opened='';return}
  if(block||req===opened)return
  opened=req
  const [type,id]=req.split(':')
  const item=type==='route'?routes.value.find(r=>r.id===id):byId.value.get(id)
  if(!item)notice.value='所选内容与当前地图不匹配。'
  else if(type==='route')useRoute(item)
  else usePoint(id)
},{immediate:true,flush:'post'})
</script>

<template>
  <aside class="navigationPanel" :class="{activeTask:manual||executing,browsing:tab!=='任务'}" aria-label="导航任务">
    <div v-if="setupVisible&&(onboard||canBrowse)" class="navTabs" role="group" aria-label="导航工作区">
      <button v-for="item in ['任务','点位','路线']" :key="item" :aria-pressed="tab===item"
        :disabled="!canBrowse||busy||!!(pointView?.editing||seed)&&tab!==item" @click="openTab(item)">{{item}}</button>
    </div>
    <PointLibrary v-if="tab==='点位'" ref="pointView" :points="points" :routes="routes" :disabled="locked||!store"
      :contains="contains" @clear="notice=''" @pick="emit('pick')" @use="usePoint" @compose="compose"
      @save="write('point',$event,savedPoints)" @update-many="write('points',$event,savedPoints)"
      @trash="removePoints([$event])" @trash-many="removePoints"/>
    <RouteEditor v-else-if="tab==='路线'&&seed" ref="editor" :seed="seed" :by-id="byId" :onboard="onboard"
      :locked="locked" :can-save="!!store" :notice="notice" @clear="notice=''" @orient="emit('orient')"
      @write="write" @back="finishDraft" @use="useDraft"/>
    <RouteLibrary v-else-if="tab==='路线'" ref="routeView" :routes="routes" :points="byId" :onboard="onboard"
      :disabled="locked||!store" :current="routeMatch?.id" @use="useRoute" @edit="editRoute"
      @trash="trash('route',[$event],()=>routeView?.saved(''))"/>
    <div v-if="notice" class="navCatalog">
      <span role="alert">{{notice}}</span>
      <Button size="sm" variant="ghost" :disabled="busy" @click="refresh">刷新</Button>
    </div>
    <div class="navPanelTitle">
      <strong v-if="!setupVisible">{{review?'回放详情':manual?'人工接管':'任务执行'}}</strong>
      <slot name="status"/>
    </div>
    <slot name="caption"/>
    <div v-if="$slots.manual" v-show="manual" class="navManual"><slot name="manual"/></div>
    <div v-if="$slots.review" v-show="review"><slot name="review"/></div>
    <div v-if="unavailable&&setupVisible&&$slots.empty" class="navEmpty"><slot name="empty"/></div>
    <TaskSetup v-if="tab==='任务'" v-show="onboard?setupVisible:available" v-model:selected="selectedStation" v-model:loops="loops"
      :points="props.points" :patrol="patrol" :onboard="onboard" :locked="locked||unavailable" :can-browse="canBrowse"
      :names="names" :route-name="routeMatch?.name" @mode="setMode" @browse="openTab"
      @edit-route="startDraft(props.points,routeMatch,false,loops)" @change="emit('change',$event)"
      @edit="(i,k,v)=>emit('edit',i,k,v)" @orient="emit('orient')">
      <template #menu v-if="available">
        <Button size="icon-sm" variant="ghost" class="navMore" aria-label="更多任务操作" aria-haspopup="true" @click="more.togglePopover()"><Ellipsis/></Button>
        <div ref="more" popover="auto" class="navMenu ws-menu" @click="more.hidePopover()">
          <slot name="tools"/>
          <button v-if="patrol&&props.points.length" id="patrolClear" :disabled="locked" @click="clearRoute">清空站点</button>
          <slot name="more"/>
        </div>
      </template>
      <slot name="editor"/>
    </TaskSetup>
    <div v-if="executing&&!manual" class="navExecution">
      <slot v-if="$slots.liveExecution" name="liveExecution"/>
      <div v-else class="navSummary">
        <b>{{teaching||snapshot?.route?.name||(patrol?'多点巡检':'单点导航')}}</b>
      </div>
      <slot name="execution" :names="snapshot?.stations.map(p=>p.name)||[]"/>
    </div>
    <slot name="details"/>
    <details v-if="$slots.advanced" v-show="!manual" class="navAdvanced">
      <summary>高级设置</summary><slot name="advanced"/>
    </details>
    <div v-if="$slots.actions" v-show="!manual&&!review" class="navExecutionControls"><slot name="actions"/></div>
  </aside>
</template>

<style src="../../shared/styles/navigation-panel.css"></style>

<style scoped>
.navigationPanel.browsing>:not(.navTabs,.pointLibrary,.routeLibrary,.routeEditor,.navCatalog){display:none}
.navTabs{margin-top:16px;background:var(--surface);display:grid;grid-template-columns:repeat(3,1fr);padding:4px;border-radius:10px;gap:4px}
.navTabs button{border:none;background:transparent;color:var(--muted);cursor:pointer;border-radius:7px;min-height:36px;font-size:15px}
.navTabs button:hover{color:var(--ink);background:var(--field)}
.navTabs button[aria-pressed=true]{background:var(--field);color:var(--ink);font-weight:600}
.navTabs button:disabled{cursor:default;opacity:.55}
.navTabs+.navPanelTitle{padding-top:0}
.navigationPanel :is(.navPanelTitle,.navExecutionControls):not(:has(>*)){display:none}
.navMore:not(:has(+.navMenu button)){display:none}
</style>
