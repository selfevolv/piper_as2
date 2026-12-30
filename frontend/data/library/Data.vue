<script setup>
import Button from '../../shared/ui/Button.vue'
import LoadingHint from '../../shared/components/LoadingHint.vue'
import {computed,defineAsyncComponent,inject,onBeforeUnmount,ref,shallowRef,watch} from 'vue'
import {useRoute,useRouter} from 'vue-router'
import {useEventListener,useTimeoutFn} from '@vueuse/core'
import {sensorRequest,SvgIcon} from '../../app/workspace.js'
import {loadPatrols} from '../../navigation/patrol/patrolStore.js'
import {loadActivities} from '../replay/activities.js'
import {catalogRows,patrolRow} from './library.js'
import Library from './Library.vue'
import ResourceDialog from './ResourceDialog.vue'

const Storage=defineAsyncComponent(()=>import('./Storage.vue'))
const dashboard=inject('config').entry==='dashboard'
const TaskDesk=defineAsyncComponent(()=>import('../capture/TaskDesk.vue'))
const RgbReplay=defineAsyncComponent(()=>import('../capture/RgbReplay.vue'))
const Playback=defineAsyncComponent(()=>import('../replay/Playback.vue'))
const Mapping=defineAsyncComponent(()=>import('../../mapping/workspace/Mapping.vue'))
const PatrolLibrary=defineAsyncComponent(()=>import('./PatrolLibrary.vue'))
const MapReview=defineAsyncComponent(()=>import('../../mapping/viewer/MapReview.vue'))
const SimReview=defineAsyncComponent(()=>import('../replay/SimReview.vue'))
const ActivityReview=defineAsyncComponent(()=>import('../replay/ActivityReview.vue'))
const route=useRoute(),router=useRouter(),layout=inject('layout')
const requested=computed(()=>[route.query.replay].flat().find(Boolean))
const map=computed(()=>route.hash==='#map'||route.hash.startsWith('#map/'))
const patrol=computed(()=>route.hash.startsWith('#patrol')?route.hash.split('/'):null)
const trash=computed(()=>route.hash==='#trash')
const library=computed(()=>route.hash==='#library'||trash.value||!!patrol.value&&!patrol.value[2])
const onboard=computed(()=>dashboard&&route.hash==='#onboard')
const managing=computed(()=>dashboard&&!trash.value&&(library.value||onboard.value))
const review=computed(()=>!!requested.value&&!map.value&&!library.value&&!onboard.value)
const items=shallowRef([]),scenes=shallowRef([]),revision=ref(0),storage=shallowRef({})
const error=ref(''),toast=ref(''),dialog=ref(),pending=ref(false)
const available=computed(()=>items.value.filter(x=>!x.deleted))
const bags=computed(()=>available.value.filter(x=>x.type==='bag'))
const item=computed(()=>{
  if(!review.value)return
  const id=patrol.value?.[2]||(route.hash.startsWith('#view/')?route.hash.slice(6):requested.value)
  return id==='latest'?bags.value.toSorted((a,b)=>b.created-a.created)[0]:available.value.find(x=>x.id===id)
})
const positions=new Map()
const show=hash=>router.push({query:route.query,hash})
const select=id=>show('#view/'+id)
const action=(op,rows)=>dialog.value.open(op,rows)
const {start}=useTimeoutFn(()=>{toast.value=''},3600,{immediate:false})
function notify(message){
  toast.value=message
  start()
}
let sequence=0
async function refresh(){
  const token=++sequence
  if(!requested.value||map.value||onboard.value){pending.value=false;return}
  pending.value=true
  const responses=await Promise.allSettled([sensorRequest('./resources',undefined,20000),loadPatrols(true),
    loadActivities(),sensorRequest('./scene-maps',undefined,15000)])
  if(token!==sequence)return
  const failed=responses.flatMap(({reason},i)=>reason?[['文件','巡检','运行记录','场景地图'][i]+' · '+reason.message]:[])
  error.value=failed.join('　')
  const [files,plans,logs,worlds]=responses.map(r=>r.value||{})
  storage.value=files.storage||{}
  revision.value=plans.revision
  items.value=catalogRows(files.items||[],plans,logs.items||[],worlds.items||[])
  const directory=new Map((worlds.scenes||[]).map(s=>[s.id,s]))
  for(const row of items.value)if(row.sceneId&&!directory.has(row.sceneId)){
    directory.set(row.sceneId,{id:row.sceneId,name:row.scene||row.sceneId})
  }
  scenes.value=[...directory.values()]
  pending.value=false
}
watch([requested,map,onboard,()=>layout.tasksVersion],refresh,{immediate:true})
watch([item,trash],()=>{layout.detailTitle=trash.value?'回收站':item.value?.name||''},{immediate:true})
watch([review,item,pending],()=>{
  if(review.value&&!pending.value&&!item.value&&!error.value){
    notify('资源已移入回收站或不可用')
    router.replace({query:route.query,hash:'#library'})
  }
},{immediate:true,flush:'post'})
onBeforeUnmount(()=>{sequence++;layout.detailTitle=''})
useEventListener(document,'keydown',event=>{
  if(event.key==='Escape'&&review.value&&!event.defaultPrevented&&
    !event.target.closest('input,textarea,select')&&!document.querySelector('dialog[open]'))show('#library')
})
</script>

<template>
<RgbReplay v-if="!requested&&dashboard&&route.query.rgb" :key="route.query.rgb" :name="route.query.rgb"/>
<TaskDesk v-else-if="!requested"/>
<template v-else>
  <Teleport to="#pageActions" defer>
    <div id="resourceHeader" v-if="!map">
      <Button :variant="trash?'outline':'default'" size="sm" v-if="library" id="resourceImport" :class="trash?'warn':'dcPrimary'"
        :disabled="trash&&!items.some(x=>x.deleted)"
        @click="trash?action('purge',items.filter(x=>x.deleted)):action('import')">
        <SvgIcon v-if="!trash" name="upload"/>{{ trash?'清空回收站':'导入数据' }}
      </Button>
      <Button variant="outline" size="sm" v-if="item" id="resourceExport" @click="action('export',[item])"><SvgIcon name="download"/>导出</Button>
    </div>
  </Teleport>
  <div class="dataShelf" :class="{'managed-library':managing&&!onboard}">
  <Storage v-if="managing" :onboard="onboard" @show="show" @refresh="refresh"/>
  <Library :visible="library" :trash="trash" :items="items" :scenes="scenes" :tab="patrol?.[1]" :pending="pending"
    :storage="storage" :error="error" @refresh="refresh" @show="show" @action="action" @notify="notify"/>
  </div>
  <ResourceDialog ref="dialog" :storage="storage" :items="items" :revision="revision" :scenes="scenes" @refresh="refresh" @notify="notify"/>
  <div id="dcToast" role="status" v-if="toast">{{ toast }}</div>
  <Mapping v-if="map" :hash="route.hash"/>
  <PatrolLibrary v-else-if="item&&patrolRow(item)" :key="item.id" :item="item" :items="items" @action="action" @notify="notify" @select="select"/>
  <ActivityReview v-else-if="item?.type==='activity'" :key="item.id" :item="item" :items="items" @select="select"/>
  <div id="recordingPanel" v-else-if="item?.type==='bag'||item?.mode==='grid'">
    <Playback :key="item.id" :item="item" :bags="bags" :positions="positions" @show="show"/>
  </div>
  <div v-else-if="item" :key="item.id" id="localReview">
    <MapReview v-if="item.type==='map'" :item="item" :items="items" @show="show"/>
    <SimReview v-else :item="item" :items="items" :positions="positions" @select="select"/>
  </div>
  <div v-else-if="review" class="dataState" role="status">
    <LoadingHint v-if="pending">正在读取资源…</LoadingHint>
    <template v-else-if="error">
      <p>{{ error }}</p>
      <div><Button variant="outline" size="sm" @click="show('#library')">返回资源库</Button> <Button variant="outline" size="sm" @click="refresh">重试</Button></div>
    </template>
  </div>
</template>
</template>

<style>
.dataShelf{display:contents}
.dataShelf.managed-library{display:flex;flex-direction:column;height:calc(100dvh - var(--bench-top,58px));min-height:520px}
.managed-library #libraryPanel{height:auto;flex:1;min-height:320px}
</style>
