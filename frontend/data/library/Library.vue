<script setup>
import Input from '../../shared/ui/Input.vue'
import Button from '../../shared/ui/Button.vue'
import LoadingHint from '../../shared/components/LoadingHint.vue'
import {computed,defineAsyncComponent,inject,nextTick,ref,watch} from 'vue'
import {useEventListener,onClickOutside} from '@vueuse/core'
import {SvgIcon} from '../../app/workspace.js'
import {fields,bytes,types,glyph,columns,category,filtered,canClassify} from './library.js'
import {origins,originOf,sourceLabel,isRun,pairFor} from './archive.js'
import ResourceCard from './ResourceCard.vue'
import ResourceFacts from './ResourceFacts.vue'
import {patrolLink} from '../../navigation/patrol/patrolStore.js'
import MapLink from '../../mapping/workspace/MapLink.vue'

const RunCompare=defineAsyncComponent(()=>import('../replay/RunCompare.vue'))

const props=defineProps({items:Array,visible:Boolean,storage:Object,trash:Boolean,error:String,scenes:Array,pending:Boolean,tab:String})
const emit=defineEmits(['show','action','refresh','notify'])
const scroll=ref(),list=ref(),menu=ref(),popup=ref(),detailWidth=ref(340)
const filter=ref('all'),query=ref(''),sort=ref('recent'),mode=ref('list')
const bench=inject('bench')
const origin=ref('all'),scene=ref('all'),time=ref('all'),pair=ref(null),collapsed=ref(false)
const times={all:'全部时间',today:'今天',7:'最近 7 天',30:'最近 30 天',90:'最近 90 天',unknown:'时间未知'}
const sceneOptions=computed(()=>props.scenes.filter(s=>props.items.some(r=>r.sceneId===s.id&&!r.deleted)))
const tabRow={points:'point',routes:'route',results:'result'}
const focusedType=ref('')
watch(()=>props.tab,tab=>{
  if(!tab)return
  focusedType.value=tabRow[tab]||''
  filter.value=tab==='results'?'sim':'patrol'
  scene.value=origin.value=time.value='all'
  query.value=''
},{immediate:true})
const selected=ref(new Set())
let anchor='',focus='',saved,top=0
const runs=computed(()=>props.items.filter(isRun).sort((a,b)=>b.created-a.created))
const subset=computed(()=>filtered(props.items,{trash:props.trash,origin:origin.value,scene:scene.value,
  time:time.value,query:query.value,sort:sort.value}))
const count=kind=>subset.value.filter(r=>category(r,kind)).length
const shown=computed(()=>subset.value.filter(r=>props.trash||category(r,filter.value)&&(!focusedType.value||r.type===focusedType.value)))
const filteredBy=computed(()=>query.value||!props.trash&&(scene.value!=='all'||origin.value!=='all'||time.value!=='all'||focusedType.value))
const emptyTitle=computed(()=>{
  if(filteredBy.value)return '没有符合条件的资源'
  if(props.trash)return '回收站为空'
  return filter.value==='all'?'暂无资源':'暂无'+types[filter.value]
})
function reset(){
  query.value=''
  if(props.trash)return
  focusedType.value=''
  origin.value=time.value=scene.value='all'
}
function changeTab(id){
  filter.value=id
  focusedType.value=''
  if(props.tab)emit('show','#library')
  clear()
}
const cols=computed(()=>columns[props.trash?'trash':filter.value])
const template=computed(()=>'18px minmax(216px,2.35fr) '+cols.value.map(k=>k.endsWith('时间')?'145px':k==='场景'?'minmax(118px,1.45fr)':'minmax(80px,.85fr)').join(' ')+' 36px')
const chosen=computed(()=>shown.value.filter(x=>selected.value.has(x.id)))
const single=computed(()=>chosen.value.length===1?chosen.value[0]:null)
const readonly=computed(()=>chosen.value.some(x=>x.readonly))
const openTitle=r=>({map:'查看地图',route:'查看路线',point:'查看巡检点',result:'查看结果',activity:'查看记录'})[r.type]||'查看回放'
const eligible=computed(()=>chosen.value.filter(canClassify))
const href=computed(()=>patrolLink(single.value,bench))
function openPatrol(){
  const b=single.value?.binding
  if(b?.kind==='scene')Object.assign(bench,{requestedScene:b.id,requestedMapId:b.version})
}
function compare(){
  pair.value=pairFor(runs.value,chosen.value)
}
function clear(){
  selected.value.clear()
  anchor=focus=''
}
function action(op){
  popup.value=null
  emit('action',op,op==='classify'?eligible.value:chosen.value)
}
function open(row){
  popup.value=null
  if(props.trash)emit('action','restore',[row])
  else emit('show','#view/'+row.id)
}
function pick(id,event={},toggle=false){
  const ids=selected.value,idx=v=>shown.value.findIndex(x=>x.id===v)
  if(!event.ctrlKey&&!event.metaKey&&!toggle)ids.clear()
  if(event.shiftKey&&anchor&&idx(anchor)>=0){
    const a=idx(anchor),b=idx(id)
    for(const row of shown.value.slice(Math.min(a,b),Math.max(a,b)+1))ids.add(row.id)
  }else{
    if(ids.has(id))ids.delete(id)
    else ids.add(id)
    anchor=id
  }
  collapsed.value=false
  focus=id
}
function all(){selected.value=new Set(shown.value.map(x=>x.id))}
async function context(e,row){
  if(!selected.value.has(row.id))pick(row.id)
  const button=e.currentTarget.getBoundingClientRect()
  const x=e.detail||e.type==='contextmenu'?e.clientX:button.left
  const y=e.detail||e.type==='contextmenu'?e.clientY:button.bottom
  popup.value={left:'0px',top:'0px'}
  await nextTick()
  if(!menu.value)return
  const rect=menu.value.getBoundingClientRect()
  const edge=(offset,size)=>'clamp(6px, '+offset+'px, calc(100% - '+(size+6)+'px))'
  popup.value={left:edge(x,rect.width),top:edge(y,rect.height)}
  menu.value.querySelector('button')?.focus({preventScroll:true})
}
function moveMenu(event){
  const items=[...menu.value.querySelectorAll('button')]
  const i=items.indexOf(event.target)
  items[(i+(event.key==='ArrowDown'?1:-1)+items.length)%items.length].focus()
}
onClickOutside(menu,()=>{popup.value=null})
async function copy(){
  popup.value=null
  try{await navigator.clipboard.writeText(single.value.name);emit('notify','名称已复制')}
  catch{emit('notify','复制失败')}
}
function resize(e){
  if(e.currentTarget.hasPointerCapture(e.pointerId))detailWidth.value=Math.max(285,Math.min(540,innerWidth-e.clientX))
}
watch([query,sort,filter,origin,scene,time,focusedType],()=>{if(scroll.value)scroll.value.scrollTop=0})
watch(sceneOptions,options=>{
  if(scene.value!=='all'&&scene.value!=='@none'&&!options.some(s=>s.id===scene.value))scene.value='all'
})
watch(shown,items=>{
  const ids=new Set(items.map(x=>x.id))
  for(const id of selected.value)if(!ids.has(id))selected.value.delete(id)
  popup.value=null
})
watch(()=>props.visible,on=>{
  if(on)nextTick(()=>{if(scroll.value)scroll.value.scrollTop=top})
  else{top=scroll.value.scrollTop;popup.value=null;pair.value=null}
})
watch(()=>props.trash,bin=>{
  if(bin)saved={query:query.value,selected:new Set(selected.value),top:scroll.value.scrollTop}
  selected.value=bin?new Set():saved?.selected||new Set()
  query.value=bin?'':saved?.query||''
  nextTick(()=>{scroll.value.scrollTop=bin?0:saved?.top||0})
},{flush:'sync'})
useEventListener(document,'keydown',e=>{
  if(!props.visible||e.defaultPrevented||document.querySelector('dialog[open]')||
    e.target.closest('input:not([type=checkbox]),textarea,select,[contenteditable]'))return
  if(e.key==='Escape'){
    if(popup.value){popup.value=null;scroll.value.focus({preventScroll:true})}
    else if(chosen.value.length)clear()
    else if(props.trash)emit('show','#library')
    else return
  }else if((e.ctrlKey||e.metaKey)&&e.key.toLowerCase()==='a')all()
  else if(['ArrowUp','ArrowDown'].includes(e.key)&&shown.value.length){
    const i=shown.value.findIndex(x=>x.id===focus)
    const index=Math.min(shown.value.length-1,Math.max(0,i+(e.key==='ArrowUp'?-1:1)))
    pick(shown.value[index].id,e)
    list.value.children[index].scrollIntoView({block:'nearest'})
  }else if(e.key==='Enter'&&single.value&&!e.target.closest('button'))open(single.value)
  else if(e.key==='F2'&&single.value&&!readonly.value&&!props.trash)action('rename')
  else if(e.key==='Delete'&&chosen.value.length&&!readonly.value)action(props.trash?'purge':'trash')
  else return
  e.preventDefault()
})
</script>

<template>
<div id="libraryPanel" :hidden="!visible">
  <Teleport to="#navigationSource" defer>
    <div v-if="visible&&!trash" id="libraryScope">
      <label class="sceneFilter">
        <SvgIcon name="map" :size="17"/>
        <select v-model="scene" aria-label="资源场景" id="resourceScene">
          <option value="all">全部场景</option>
          <option v-for="s in sceneOptions" :key="s.id" :value="s.id">{{ s.name }}</option>
          <option value="@none">未归属</option>
        </select>
      </label>
      <div class="originFilter">来源
        <div id="resourceOrigins" role="group" aria-label="资源来源" class="ws-switch">
          <Button variant="ghost" size="sm" v-for="(title,id) in origins" :key="id" :data-origin="id" :aria-pressed="origin===id"
            @click="origin=id;clear()">{{ title }}</Button>
        </div>
      </div>
    </div>
  </Teleport>
  <div class="libraryBar">
    <div id="resourceTypes" role="group" aria-label="资源类型" v-if="!trash">
      <Button variant="ghost" size="sm" v-for="(title,id) in types" :key="id" :data-type="id" :aria-pressed="filter===id"
        @click="changeTab(id)">{{ title }}<small>{{ count(id) }}</small></Button>
    </div>
    <div class="libraryTools" :hidden="chosen.length>=2">
      <label class="librarySearch"><SvgIcon name="find" :size="16"/><Input type="search" id="resourceSearch" v-model="query" aria-label="搜索资源" placeholder="搜索名称、版本或日期"/></label>
      <select v-if="!trash" id="resourceTime" v-model="time" aria-label="资源时间">
        <option v-for="(name,id) in times" :key="id" :value="id">{{ name }}</option>
      </select>
      <Button variant="ghost" size="sm" v-if="!trash" class="compareRuns" @click="compare" title="运行对比"><SvgIcon name="layers"/>对比</Button>
    <select id="resourceSort" v-model="sort" aria-label="资源排序">
      <option value="recent">最新优先</option><option value="oldest">最早优先</option><option value="name">按名称</option>
      <option value="size">文件大小</option><option value="duration">录制时长</option>
    </select>
    <Button variant="outline" size="icon-sm" title="仅刷新资源列表" aria-label="刷新资源" @click="$emit('refresh')"><SvgIcon name="reset"/></Button>
    <div id="resourceLayout" class="ws-switch" role="group" aria-label="显示方式">
      <Button variant="ghost" size="icon-sm" v-for="[id,label] in [['list','列表视图'],['cards','缩略图视图']]" :key="id" class="ws-tool"
        :title="label" :aria-label="label" :aria-pressed="mode===id" :data-layout="id" @click="mode=id"><SvgIcon :name="id"/></Button>
    </div>
  </div>
  <div id="bulk" :hidden="chosen.length<2">
    <b>已选 {{ chosen.length }} 项</b>
    <Button variant="outline" size="sm" v-if="!trash&&eligible.length" @click="action('classify')">批量归类</Button>
    <Button variant="outline" size="sm" v-if="chosen.length===2&&chosen.every(isRun)" @click="compare">运行对比</Button>
    <Button variant="outline" size="sm" @click="action(trash?'restore':'export')">{{ trash?'恢复':'批量导出' }}</Button>
    <Button variant="ghost" size="sm" v-if="!readonly" class="warn" @click="action(trash?'purge':'trash')">{{ trash?'永久删除':'移入回收站' }}</Button>
    <Button variant="ghost" size="icon-sm" aria-label="取消选择" class="ws-tool" @click="clear"><SvgIcon name="close"/></Button>
  </div>
  </div>
  <div v-if="error&&!pending" class="dataError" role="alert">
    <SvgIcon name="warning"/><span>{{ error }}</span><Button variant="outline" size="sm" @click="$emit('refresh')">重试</Button>
  </div>
  <div id="resourceDesk" :aria-busy="pending">
    <div id="libraryScroll" ref="scroll" tabindex="0" aria-label="资源" :data-layout="mode" :style="{'--cols':template}"
      @scroll="popup=null" @click="!$event.target.closest('article,#columns')&&clear()">
      <div id="columns" :hidden="mode!=='list'">
        <input type="checkbox" aria-label="全选" :disabled="!shown.length" :checked="!!chosen.length&&chosen.length===shown.length"
          :indeterminate="!!chosen.length&&chosen.length!==shown.length" @change="$event.target.checked?all():clear()">
        <span>名称</span><span v-for="col in cols" :key="col">{{ col }}</span><span>操作</span>
      </div>
      <div id="resourceList" ref="list">
        <article v-for="row in shown" :key="row.id" :class="['resource',row.type,{chosen:selected.has(row.id)}]"
          :data-id="row.id" :data-type="row.type" :data-scene="row.sceneId" :data-grid="row.hasGrid" :data-mode="row.mode" @click="pick(row.id,$event)" @contextmenu.prevent="context($event,row)"
          @dblclick="!$event.target.closest('input,button')&&open(row)">
          <ResourceCard :items="items" v-if="visible&&mode==='cards'&&!trash" class="thumbnail" :item="row"/>
          <input type="checkbox" :aria-label="'选择 '+row.name" :checked="selected.has(row.id)" @click.stop="pick(row.id,$event,true)">
          <div class="resourceMain" :title="row.name">
            <SvgIcon :name="glyph[row.type]" :size="19"/><b>{{ row.name }}</b>
            <small class="resourceOrigin" :data-origin="originOf(row)" :title="row.originNote">{{ sourceLabel(row) }}</small>
          </div>
          <span v-for="k in mode==='cards'?['类型',trash?'删除时间':'创建时间']:cols" :key="k" class="dcCell" :title="String(fields(row)[k]??'')">{{ fields(row)[k]??'—' }}</span>
          <Button variant="ghost" size="icon-sm" class="ws-tool" title="更多操作" aria-label="更多操作" @click.stop="context($event,row)"><SvgIcon name="more"/></Button>
        </article>
      </div>
      <div v-if="!shown.length&&(pending||!error)" id="libraryStatus" class="dataState" role="status">
        <LoadingHint v-if="pending">正在读取资源…</LoadingHint>
        <template v-else>
          <SvgIcon :name="filteredBy?'find':trash?'trash':'data'" :size="36"/>
          <b>{{ emptyTitle }}</b>
          <Button variant="ghost" size="sm" v-if="filteredBy" @click="reset">清除筛选</Button>
          <Button variant="outline" size="sm" v-else-if="trash" @click="$emit('show','#library')">返回资源库</Button>
          <Button variant="ghost" size="sm" v-else-if="filter!=='all'" @click="changeTab('all')">查看全部资源</Button>
        </template>
      </div>
    </div>
    <aside id="resourceDetail" v-if="single&&!collapsed" aria-label="资源详情" :key="single.id" :style="{width:detailWidth+'px'}">
      <div id="divider" @pointerdown="$event.currentTarget.setPointerCapture($event.pointerId)" @pointermove="resize"></div>
      <div class="ws-heading">
        <h2 id="detailName" :title="single.name">{{ single.name }}</h2>
        <small v-if="readonly">只读</small>
        <Button variant="ghost" size="icon-sm" class="ws-tool" title="重命名" aria-label="重命名" v-if="!trash&&!readonly" @click="action('rename')"><SvgIcon name="edit"/></Button>
        <Button variant="ghost" size="icon-sm" class="ws-tool" title="收起资源详情" aria-label="收起资源详情" @click="collapsed=true"><SvgIcon name="close"/></Button>
      </div>
      <div class="detailBody">
      <ResourceCard id="quickView" :items="items" v-if="visible&&!trash" :item="single" interactive/>
      <template v-if="!trash">
        <MapLink v-if="single.type==='map'" :item="single"/>
        <a v-else-if="href" class="mapLink" :href="href" @click="openPatrol"><SvgIcon name="trail"/>在导航中打开</a>
        <Button variant="ghost" size="sm" v-if="eligible.length" class="assignResource" @click="action('classify')">归类场景与来源</Button>
      </template>
      <ResourceFacts :item="single" :items="items" @select="$emit('show','#view/'+$event)"/>
      </div>
      <div id="detailActions">
        <Button size="sm" class="dcPrimary" @click="open(single)">{{ trash?'恢复':openTitle(single) }}</Button>
        <Button variant="ghost" size="icon-sm" v-if="!trash" class="ws-tool" title="导出" aria-label="导出" @click="action('export')"><SvgIcon name="download"/></Button>
        <Button variant="ghost" size="icon-sm" class="ws-tool" title="更多操作" aria-label="更多操作" @click="context($event,single)"><SvgIcon name="more"/></Button>
      </div>
    </aside>
  </div>
  <div id="libraryFoot">
    <Button variant="ghost" size="sm" v-if="single" class="togglePreview" :aria-expanded="!collapsed" @click="collapsed=!collapsed"><SvgIcon name="fold"/>{{ collapsed?'展开详情':'收起详情' }}</Button>
    <Button variant="ghost" size="sm" v-if="!trash&&focusedType" @click="changeTab(filter)">{{ {point:'只看巡检点',route:'只看路线',result:'只看执行结果'}[focusedType] }} ×</Button>
    <Button variant="ghost" size="sm" v-if="filteredBy&&shown.length" @click="reset">清除筛选</Button>
    <span id="resourceCount" role="status">{{ pending?(shown.length?'正在刷新…':''):'共 '+shown.length+' 项' }}{{ single?'　已选 1 项':'' }}</span>
    <Button variant="ghost" size="sm" id="storage" @click="$emit('action','configure')" title="存储设置">资源占用 {{ bytes(storage.used) }}<SvgIcon name="next" :size="13"/></Button>
    <Button variant="ghost" size="sm" id="trash" :hidden="trash" @click="$emit('show','#trash')"><SvgIcon name="trash"/>回收站 {{ items.filter(x=>x.deleted).length }}</Button>
  </div>
  <div v-if="popup" ref="menu" class="dcMenu" role="group" aria-label="资源操作" :style="popup" @keydown.down.stop.prevent="moveMenu" @keydown.up.stop.prevent="moveMenu">
    <template v-if="single&&!trash">
      <Button variant="ghost" size="sm" @click="open(single)">{{ openTitle(single) }}</Button>
      <Button variant="outline" size="sm" v-if="!readonly" @click="action('rename')">重命名</Button>
      <Button variant="outline" size="sm" @click="copy">复制资源名称</Button>
    </template>
    <Button variant="outline" size="sm" v-if="!trash&&eligible.length" @click="action('classify')">归类场景与来源</Button>
    <Button variant="outline" size="sm" @click="action(trash?'restore':'export')">{{ trash?'恢复':'导出' }}</Button>
    <Button variant="ghost" size="sm" v-if="!readonly" class="warn" @click="action(trash?'purge':'trash')">{{ trash?'永久删除':'移入回收站' }}</Button>
  </div>
  <RunCompare v-if="pair&&visible&&!trash" :runs="runs" :initial="pair" @close="pair=null"/>
</div>
</template>

<style scoped>
#libraryPanel .libraryBar{gap:8px 16px;padding-block:9px;background:var(--panel)}
.libraryBar #resourceTypes{gap:3px;height:auto;padding:3px;background:var(--field);border-radius:9px}
#resourceTypes button[data-slot]{padding:0 9px;gap:5px;height:30px;font-size:13px;border:0;border-radius:6px}
#resourceTypes button[data-slot][aria-pressed=true]{background:var(--panel);color:var(--ink);box-shadow:0 1px 3px #0002}
#resourceTypes button[data-slot] small{margin:0;min-width:0;color:var(--muted);background:none;padding:0}
#libraryPanel .libraryTools,#libraryPanel #bulk{min-height:36px}
.libraryBar .librarySearch{height:34px}
.libraryBar #resourceSearch{padding:0;border:0;background:transparent;color:var(--ink);box-shadow:none;height:30px;font-size:13px}
.dcMenu button[data-slot]{justify-content:flex-start;width:100%;border:0;background:none;box-shadow:none}
#libraryFoot button[data-slot]{height:28px}
#libraryPanel #bulk button.warn{color:var(--danger)}
@media(max-width:1350px){.libraryBar #resourceTypes{max-width:100%}}
</style>
