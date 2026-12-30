<script setup>
import Button from '../../shared/ui/Button.vue'
import {computed,inject,ref,watch} from 'vue'
import {storeToRefs} from 'pinia'
import {onKeyStroke} from '@vueuse/core'
import {SvgIcon} from '../../app/workspace'
import ReleaseRecord from './ReleaseRecord.vue'
import OrinOffline from './OrinOffline.vue'
import SshSetup from '../device/SshSetup.vue'
import OrinResources from './OrinResources.vue'
import OrinServices from './OrinServices.vue'
import OrinDetail from './OrinDetail.vue'
import {useDevice} from '../device/device'
import {date,links,useOrin} from './orin'

const device=useDevice()
const bench=inject('bench')
const offline=ref()
const orin=useOrin()
const {report,error,busy,history,view,selected}=storeToRefs(orin)
const {query}=orin
const modules=computed(()=>report.value?.modules||[])
const labels=computed(()=>Object.fromEntries(modules.value.map(m=>[m.id,m.label])))
const task=computed(()=>report.value?.task)
const unavailable=computed(()=>busy.value||!report.value?.reachable)
const currentId=ref('')
const current=computed(()=>modules.value.find(m=>m.id===currentId.value))
const historyPanel=ref(null)
const expanded=ref('')
const isExpanded=item=>!!expanded.value&&expanded.value===item.token&&task.value?.token===item.token
watch(historyPanel,panel=>panel?.scrollIntoView({block:'start'}),{flush:'post'})
watch(()=>[report.value?.target,report.value?.profile,report.value?.host],(next,prev)=>{
  if(next.some((v,i)=>v!==prev[i]))currentId.value=''
})
onKeyStroke('Escape',e=>{
  if(!e.defaultPrevented&&!document.querySelector('dialog[open]'))currentId.value=''
})
function showService(id,mode){
  currentId.value=id
  if(mode)query(mode,id)
}
function showHistory(toggle=true){
  const panel=historyPanel.value
  if(!panel)return query('history')
  panel.open=!toggle||!panel.open
  if(panel.open)panel.scrollIntoView({block:'start'})
}
function details(token){
  expanded.value=expanded.value===token&&task.value?.token===token?'':token
  if(expanded.value&&task.value?.token!==token)query('task',token)
}
</script>

<template>
  <Teleport to="#pageActions" defer>
    <SshSetup class="orin-action" @connect="offline?.openWireless()"/>
    <template v-if="device.connected">
    <Button variant="ghost" size="sm" class="orin-action" :disabled="unavailable" @click="showHistory()"><SvgIcon name="replay"/>部署历史</Button>
    <Button variant="ghost" size="sm" class="orin-action" :disabled="busy" @click="query()"><SvgIcon name="loop"/>刷新</Button>
    </template>
  </Teleport>
  <div class="orin-page">
    <OrinOffline ref="offline" v-if="!device.connected"/>
    <div v-else class="overview">
      <div class="connections">
        <div class="endpoint">
          <b>Orin</b>
          <span class="state" :class="{online:report?.reachable,failed:!report?.reachable&&error}">
            {{report?.reachable?'SSH 可达':busy?'查询中':error?'查询失败':'未确认'}}
          </span>
          <span>{{[links[report?.transport],report?.host].filter(Boolean).join(' · ')}}</span>
        </div>
        <div class="endpoint">
          <b>AS2 机身</b>
          <span class="state" :class="{online:device.connected}">{{device.connected?'已连接':'未连接'}}</span>
          <span v-if="device.connected">{{device.panel.identity}}</span>
        </div>
        <span role="status" :title="date(report?.at)">
          {{busy?(report?.at?'正在更新 · 上次快照 '+date(report.at):'正在连接无线 SSH…'):report?.at?'更新于 '+date(report.at):''}}
        </span>
      </div>
      <div v-if="report?.target" class="target">{{report.profile==='default'?'默认设备':report.profile}} · {{report.target}}</div>
      <p v-if="error||report?.error" role="alert">{{error||report.error}}</p>
      <OrinResources :metrics="report?.metrics" :resources="report?.resources"/>

      <details v-if="history" ref="historyPanel" open>
        <summary>部署历史 · {{date(history.at)}}</summary>
        <small v-if="!history.items.length">未获取到历史记录</small>
        <ReleaseRecord v-for="item in history.items" :key="item.token" class="entry" :labels="labels" historical
          :record="isExpanded(item)?task:item" :detailed="isExpanded(item)">
          <Button variant="ghost" size="sm" v-if="item.token" class="more" :disabled="unavailable" @click="details(item.token)">
            {{isExpanded(item)?'收起详情':'查看详情'}}<SvgIcon name="next" :size="14"/>
          </Button>
        </ReleaseRecord>
        <div v-if="history.offset||history.more" class="pages">
          <Button variant="outline" :disabled="busy||!history.offset" @click="query('history','',Math.max(0,history.offset-20))">上一页</Button>
          <Button variant="outline" :disabled="busy||!history.more" @click="query('history','',history.offset+history.items.length)">下一页</Button>
        </div>
      </details>
      <OrinServices :modules="modules" :current="currentId" :busy="busy" :unavailable="unavailable" @select="showService"/>
      <Button variant="outline" size="sm" @click="bench.diagnosticTab='logs'">机载地图与日志</Button>
    </div>
    <OrinDetail v-if="current" :key="current.id" :service="current" :mode="selected===current.id?view:''"
      :busy="busy" :unavailable="unavailable" @close="currentId=''" @history="showHistory(false)" @read="query($event,current.id)"/>
  </div>
</template>

<style scoped>
.orin-page{
  --link:var(--accent,var(--brand));--amber:light-dark(#965500,#ffbd59);
  margin:calc(-1 * var(--pad));height:calc(100dvh - var(--bench-top,58px));
  position:relative;container-type:inline-size;display:flex;min-width:0;overflow-wrap:anywhere;font-size:13px
}
.overview{container-type:inline-size;flex:1;min-width:0;overflow:auto;padding:var(--pad) clamp(18px,2vw,32px)}
.orin-action,.more{display:inline-flex;align-items:center;gap:6px;background:none;border:none;padding:5px 7px;font-size:13px;white-space:nowrap}
.orin-action:hover:enabled,.more:hover:enabled{background:var(--tint);color:var(--ink)}
.connections,.endpoint,.pages{display:flex;align-items:center;flex-wrap:wrap;gap:8px 16px}
.connections{color:var(--muted);padding-bottom:14px;border-bottom:1px solid var(--edge)}
.endpoint b{font-size:16px;color:var(--ink)}
.endpoint:first-child b{font-size:21px;letter-spacing:-.4px}
.endpoint+.endpoint{padding-left:18px;border-left:1px solid var(--edge)}
.state,.orin-page :deep(.service-state){display:inline-flex;align-items:center;gap:8px;white-space:nowrap}
.state::before,.orin-page :deep(.service-state::before){content:"";width:8px;height:8px;border-radius:50%;background:var(--muted)}
.state.online,.orin-page :deep(.service-state.active){color:var(--ink)}
.state.online::before,.orin-page :deep(.service-state.active::before){background:var(--positive)}
.state.failed::before,.orin-page :deep(.service-state.failed::before){background:var(--danger)}
.orin-page :deep(.service-state.failed),[role=alert]{color:var(--danger)}
[role=status],.target,small{color:var(--muted);font-size:12px}
[role=status],.more{margin-left:auto}
.more{color:var(--link)}
.target{margin-top:10px}
.orin-page :deep(h2){font-size:17px;font-weight:600}
details{margin-top:12px;padding:0}
summary{font-weight:600;cursor:pointer}
.entry{border-top:1px solid var(--edge);padding:10px 0}
@container (max-width:950px){
  .overview:has(+aside){height:55%}
  .overview+aside{position:absolute;inset:55% 0 0;border-top:1px solid var(--edge);width:100%}
}
@container (max-width:620px){
  .endpoint+.endpoint{border:0;padding:0}
  [role=status]{margin-left:0}
}
</style>
