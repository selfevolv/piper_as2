<script setup>
import {computed,inject,ref,shallowRef,watch,onMounted,onBeforeUnmount} from 'vue'
import {useElementBounding,useEventListener,useWindowSize} from '@vueuse/core'
import {TabsRoot,TabsList,TabsTrigger,TabsContent} from 'reka-ui'
import {Activity,X,ChevronRight} from '@lucide/vue'
import Button from '../../shared/ui/Button.vue'
import {sensorRequest} from '../../app/workspace'
import {useDevice} from '../device/device'
import MotionDiagnostics from '../../navigation/mission/MotionDiagnostics.vue'
import RobotLocalization from '../../navigation/mission/RobotLocalization.js'
import OnboardInspection from '../../navigation/mission/OnboardInspection.vue'

const bench=inject('bench'),device=useDevice()
const tabs={overview:'概览',motion:'运动',navigation:'导航',logs:'系统与日志'}
const labels={ready:'就绪',running:'运行中',waiting:'等待依赖',error:'异常',recovering:'恢复中',stopping:'停止中',starting:'启动中',localizing:'定位中',loading:'加载中',idle:'未启用'}
const source=computed(()=>bench.navigationSource)
const snapshot=shallowRef({}),error=ref('')
const state=computed(()=>source.value?.state??snapshot.value)
const activeMap=computed(()=>state.value.desiredMap?.id||state.value.mapId)
const fresh=computed(()=>state.value.connected&&!state.value.stale&&!(state.value.age>=2)&&state.value.phase!=='offline')
const pose=computed(()=>fresh.value?state.value.pose:null)
const runtime=computed(()=>fresh.value?state.value.runtime:null)
const drive=computed(()=>{
 const d=state.value.drive
 return fresh.value&&d&&d.age+(state.value.age??0)<=2?d:null
})
const authorization=computed(()=>!drive.value?'未知':!drive.value.enabled?'未授权':drive.value.matched?'已授权':'授权不匹配')
const service=computed(()=>labels[runtime.value?.phase]||runtime.value?.phase||'未收到状态')
const notice=computed(()=>error.value||state.value.error||state.value.note||runtime.value?.error||'')
const close=()=>{bench.diagnosticTab=''}
function select(id){source.value?.select(id);close()}

// Live navigation already owns a stream. Elsewhere subscribe only while visible.
watch([source,()=>device.connected,()=>device.panel.identity],([nav,connected],_,cleanup)=>{
 snapshot.value={}
 error.value=''
 if(nav||!connected)return
 let disposed=false,timer
 cleanup(()=>{disposed=true;clearTimeout(timer)})
 async function read(){
   try{
     const next=await sensorRequest('/api/navigation/state',undefined,5000)
     if(disposed)return
     snapshot.value=next
     error.value=''
   }catch(e){if(disposed)return
     snapshot.value={connected:true,phase:'offline'}
     error.value=e.message
   }
   timer=setTimeout(read,1000)
 }
 read()
},{immediate:true})

// Dock beside the existing controls instead of covering the stop button.
const anchor=shallowRef(null),sheet=ref(null)
const {width}=useWindowSize()
const {left}=useElementBounding(anchor)
const inset=computed(()=>anchor.value&&left.value>width.value/2?Math.max(0,width.value-left.value):0)
const previous=document.activeElement
function findControls(){
 anchor.value=document.querySelector('.live-navigation .navigationPanel,.drive-side,.captureMotion')
}
watch([()=>state.value.connected,()=>source.value?.locked,()=>source.value?.map],findControls,{flush:'post'})
onMounted(()=>{
 findControls()
 sheet.value.focus({preventScroll:true})
})
onBeforeUnmount(()=>{if(sheet.value?.contains(document.activeElement))previous?.focus?.({preventScroll:true})})
useEventListener(document,'keydown',event=>{
 if(event.key==='Escape'&&!document.querySelector('dialog[open],:popover-open')){
   if(source.value){event.preventDefault();event.stopPropagation()}
   close()
 }
},{capture:true})
</script>

<template>
 <aside ref="sheet" class="diagnostic-sheet" tabindex="-1" role="dialog" aria-label="机载诊断" :style="{right:inset+'px'}">
  <div class="sheet-title"><Activity :size="19"/><h2>机载诊断</h2>
   <span :class="{online:state.connected}">{{state.connected?'已连接':device.connected?'读取中':'未连接'}}</span>
   <Button variant="ghost" size="icon-sm" aria-label="关闭诊断" @click="close"><X/></Button>
  </div>
  <TabsRoot v-model="bench.diagnosticTab" class="sheet-tabs">
   <TabsList aria-label="诊断分类" class="tab-list">
    <TabsTrigger v-for="(label,id) in tabs" :key="id" :value="id">{{label}}</TabsTrigger>
   </TabsList>
   <div class="sheet-body">
    <p v-if="notice" role="status">{{notice}}</p>
    <TabsContent value="overview">
     <div v-if="device.panel.identity" class="row">AS2<span>{{device.panel.identity}}</span></div>
     <h3>导航状态</h3>
     <button class="row" @click="bench.diagnosticTab='motion'">驱动授权<span>{{authorization}}</span><ChevronRight/></button>
     <button class="row" @click="bench.diagnosticTab='navigation'">导航服务<span>{{service}}</span><ChevronRight/></button>
     <div class="row">地图定位<RobotLocalization :state="state" :map-id="activeMap"/></div>
     <button class="row" @click="bench.diagnosticTab='logs'">机载地图与运行日志<ChevronRight/></button>
    </TabsContent>
    <TabsContent value="motion"><MotionDiagnostics :state="state" :show-body="!source?.showingSpeed"/></TabsContent>
    <TabsContent value="navigation">
     <h3>定位与导航</h3>
     <RobotLocalization :state="state" :map-id="activeMap"/>
     <div v-if="pose" class="row">位置与朝向<span>{{pose.slice(0,2).map(x=>x.toFixed(2)).join(', ')}} m · {{Math.round(pose[2]*180/Math.PI)}}°</span></div>
     <div v-if="fresh&&state.path?.length" class="row">规划路径<span>{{state.path.length}} 点</span></div>
     <div class="row">导航服务<span>{{service}}</span></div>
     <p v-if="runtime&&state.runtimeId">运行实例 {{state.runtimeId.slice(0,8)}}</p>
     <p v-if="runtime&&state.recoveryEnabled===false">未启用自动恢复</p>
     <p v-if="runtime?.firstFault&&runtime.firstFault.id!==runtime.lastFault?.id">初始故障 · {{runtime.firstFault.error}}</p>
     <p v-if="runtime?.lastFault">最近故障 · {{runtime.lastFault.error}} {{runtime.lastFault.signal}}</p>
     <template v-if="runtime?.components">
      <h3>导航组件</h3>
      <div v-for="(item,name) in runtime.components" :key="name">
       <div class="row">{{name}}<span>{{labels[item.phase]||item.phase}}</span></div>
       <p role="alert" v-if="item.error">{{item.error}}</p>
      </div>
     </template>
    </TabsContent>
    <TabsContent value="logs">
     <OnboardInspection v-if="state.connected" :key="device.panel.identity" :active-id="activeMap" :maps="source?.maps||[]" :locked="!source||source.locked" @select="select"/>
     <p v-else>等待 AS2 连接</p>
    </TabsContent>
   </div>
  </TabsRoot>
 </aside>
</template>

<style scoped>
.diagnostic-sheet{position:fixed;top:var(--bench-top,58px);bottom:0;z-index:45;width:min(420px,44vw);box-sizing:border-box;display:flex;flex-direction:column;background:var(--panel);border-left:1px solid var(--edge);border-right:1px solid var(--edge);box-shadow:-12px 0 30px #0002;outline:none;color:var(--ink);font:14px/1.5 var(--ui-font);overflow-wrap:anywhere}
.sheet-title,.row,.tab-list{display:flex;align-items:center;gap:10px}
.sheet-title{padding:18px 20px 15px}
.sheet-title h2{margin:0 auto 0 0;font-size:18px}
.sheet-title span{font-size:13px;color:var(--muted)}
.sheet-title .online{color:var(--positive)}
.sheet-tabs{min-height:0;display:flex;flex-direction:column}
.tab-list{background:var(--surface);margin:0 18px;border-radius:10px;padding:4px;gap:3px}
.tab-list button{flex:auto;border:none;background:none;padding:7px 3px;font:inherit;color:var(--muted);border-radius:7px}
.tab-list [data-state=active]{background:var(--field);color:var(--ink);font-weight:600}
.sheet-body{padding:20px;overflow:auto;overscroll-behavior:contain}
.sheet-body h3{font-size:15px;margin:0 0 12px}
.sheet-body .row+h3{margin-top:24px}
.row{width:100%;text-align:left;background:transparent;color:inherit;border:0;border-radius:0;border-bottom:1px solid var(--edge);padding:12px 0;font:inherit;justify-content:space-between}
.row span{margin-left:auto;color:var(--muted)}
.row svg{width:16px;color:var(--muted)}
button.row:hover{color:var(--accent)}
.sheet-body :deep(.robotLocation){min-width:0}
.sheet-body :deep(.robotLocation em){display:block;font-style:normal;color:var(--muted)}
.sheet-body :deep(summary),button{cursor:pointer}
.sheet-body :deep([role=alert]){color:var(--danger)}
.sheet-body :deep(.diagnostics){font-size:14px;color:var(--muted);font-variant-numeric:tabular-nums}
.sheet-body :deep(.diagnostics header){position:static;height:auto}
</style>
