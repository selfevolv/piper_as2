<script setup>
import {computed, ref, shallowRef, inject, onMounted, onBeforeUnmount, watchEffect} from 'vue'
import {useDocumentVisibility} from '@vueuse/core'
import {useLivePose} from '../perception/state/useLivePose.js'
import Button from '../shared/ui/Button.vue'
import {ArrowRight, ChevronRight, ScanLine, Activity, Axis3d, Waypoints} from '@lucide/vue'
import JointTable from '../shared/components/JointTable.vue'
import TwinPanel from '../shared/components/TwinPanel.vue'
import {Euler, Quaternion} from 'three'

const layout = inject('layout')
const visible = useDocumentVisibility()
const {device, angles, joints} = useLivePose(() => visible.value === 'visible')
const number=(n,suffix,places=0)=>Number.isFinite(n)?n.toFixed(places)+suffix:'—'
const date=d=>new Date(d).toLocaleDateString('zh-CN',{timeZone:'Asia/Shanghai'})
const time=d=>new Date(d).toLocaleTimeString('zh-CN',{hour12:false,timeZone:'Asia/Shanghai'})
const modes={0:'阻尼',1:'趴下',2:'站立',3:'普通步态',4:'跑步步态',5:'攀爬步态',12:'恢复站立',13:'机身高度控制',15:'机身姿态控制',23:'坐姿'}

const recordings=shallowRef([]), empty=ref('读取录包…')
const status=computed(()=>device.value===undefined?'读取中…':!device.value?'状态不可用':device.value.connected?'已连接':'未连接')
const motionMode=computed(()=>{
  const mode=device.value?.connected?device.value.mode:null
  return mode==null?'—':modes[mode]||'FSM '+mode
})
const mode = computed(() => angles.value || joints.value ? '实时数据' : '模型预览')
const orientation = computed(() => ['横滚','俯仰','偏航'].map((k,i) => k+' '+number(angles.value?.[i],'°',2)).join('　　 '))
const controller = new AbortController()
const twin = ref()
onMounted(() => {
  recent(controller.signal).then(list => {
    recordings.value = list
    empty.value = '暂无录包'
  }).catch(() => { empty.value = '无法读取录包，请打开数据页重试' })
  let last
  watchEffect(() => {
    const key = JSON.stringify([angles.value,joints.value])
    if (last === key) return
    last = key
    const q = angles.value && new Quaternion().setFromEuler(new Euler(...angles.value.map(x=>x*Math.PI/180),'ZYX'))
    twin.value?.update(q && [q.w,q.x,q.y,q.z], joints.value?.map(q=>({q})))
  })
})
onBeforeUnmount(() => {
  controller.abort()
})

async function recent(signal){
  const response=await fetch('/api/overview',{cache:'no-store',signal})
  if(!response.ok)throw Error()
  const {recordings,sensors}=await response.json()
  return recordings.map(({name,created,count,title,seconds})=>({
    name,link:sensors+'/?replay='+encodeURIComponent(name),
    label:title||date(created)+'  '+time(created), title:date(created)+' '+time(created)+' · '+count+' 条消息',
    caption:number(seconds,' s',2)+' · '+(Number.isFinite(count)?count.toLocaleString()+' 条消息':'数量未知')
  }))
}

</script>
<template>
  <div class="overview-grid">
    <section class="model-card">
      <TwinPanel ref="twin" :mode="mode" :angles="orientation"/>
    </section>
    <section class="device-card">
      <div class="device-readings">
        <div class="ws-heading">
          <h2><Activity/>设备状态</h2>
          <span id="connection" role="status" :class="{online:device?.connected,unavailable:device===null}">{{ status }}</span>
        </div>
        <dl>
          <div><dt>设备地址</dt><dd id="address">{{ device?.connected&&device.ip||'—' }}</dd></div>
          <div><dt>运动状态</dt><dd id="motionMode">{{ motionMode }}</dd></div>
          <div><dt>运动反馈</dt><dd id="feedback">{{ number(device?.connected?device.age_ms:null,' ms 前') }}</dd></div>
        </dl>
        <h2><Axis3d/>机身姿态</h2>
        <dl class="attitude">
          <div v-for="(axis,i) in ['横滚','俯仰','偏航']" :key="axis">
            <dt>{{ axis }}</dt><dd :id="['roll','pitch','yaw'][i]">{{ number(angles?.[i], '°', 2) }}</dd>
          </div>
        </dl>
        <h2><Waypoints/>关节反馈</h2>
        <JointTable class="legs" :hidden="!joints" :angles="joints"/>
        <p v-if="!joints" class="device-hint" role="status">
          {{ device===null?'状态读取失败，重试中':device?.connected?'等待关节数据':'未连接设备' }}
        </p>
      </div>
      <Button as-child class="drive-link"><RouterLink to="/real">进入真机控制<ArrowRight/></RouterLink></Button>
    </section>
    <section class="recent" :hidden="layout.hideRecent">
      <div class="ws-heading">
        <h2>最近工作</h2><Button as-child variant="ghost" size="sm"><RouterLink to="/sensors/?replay=latest#library">查看全部<ChevronRight/></RouterLink></Button>
      </div>
      <div id="recentList">
        <RouterLink v-for="rec in recordings" :key="rec.name" :to="rec.link" :title="rec.title">
          <span><ScanLine :size="19"/></span>
          <div><b>{{rec.label}}</b><small>{{rec.caption}}</small></div>
        </RouterLink>
        <span v-if="!recordings.length" role="status">{{empty}}</span>
      </div>
    </section>
  </div>
</template>

<style>
.overview-grid{
  display:grid;grid-template-columns:minmax(0,1fr) var(--side);grid-template-rows:minmax(0,1fr) auto;
  gap:16px;height:calc(100dvh - var(--bench-top,58px) - 2 * var(--pad));min-height:520px;
}
.overview-grid:has(.recent[hidden]){grid-template-rows:1fr}
.overview .model-card{position:relative;min-height:0}
.overview #twin:not(.expanded){position:absolute;inset:0}
.overview #twin:not(.expanded) #robot{height:100%;flex:1;min-height:0}
.overview #twin:not(.expanded) .rpy{display:none}
.overview #twin:not(.expanded) .bar{position:absolute;inset:0 0 auto;z-index:2;background:transparent;padding:14px 16px;pointer-events:none}
.overview #twin:not(.expanded) .bar button{pointer-events:auto}
.overview #twin:not(.expanded) .indicators{top:56px;left:16px}
.overview .device-card{min-height:0;padding:18px;display:flex;flex-direction:column;gap:16px}
.overview .device-readings{display:grid;gap:12px;align-content:start;overflow:auto;overscroll-behavior:contain;scrollbar-width:thin}
.overview .device-card .drive-link{flex:none}
.overview .device-card #connection{background:var(--surface);padding:3px 9px;border-radius:8px;font-size:12px}
.overview .device-card h2 svg{width:16px;height:16px;color:var(--muted)}
.overview .device-card h2{display:flex;align-items:center;gap:8px;font-size:14px;font-weight:600}
.overview :is(#connection,.device-hint,dt){font-size:13px;color:var(--muted)}
.overview #connection::before{content:"";display:inline-block;vertical-align:2px;width:7px;height:7px;margin-right:6px;background:currentColor;border-radius:50%}
.overview #connection.online{color:var(--positive)}
.overview #connection.unavailable{color:var(--danger)}
.overview .device-card dl{margin:0;padding-bottom:16px;border-bottom:1px solid var(--edge)}
.overview .device-card dl:not(.attitude){display:grid;gap:8px}
.overview .device-card dl:not(.attitude)>div{display:flex;justify-content:space-between;align-items:center;gap:12px}
.overview .device-card dd{margin:0;font-weight:550;overflow-wrap:anywhere;text-align:right}
.overview .attitude>div{background:var(--surface);border-radius:8px;padding:6px 8px}
.overview .attitude{display:grid;gap:5px;grid-template-columns:repeat(3,minmax(0,1fr))}
.overview .attitude dd{text-align:left;white-space:nowrap;margin-top:3px}
.overview .device-hint{margin:0}
.overview .drive-link{margin-top:auto;min-height:36px}
.overview .recent{grid-column:1/-1;padding:12px 16px}
.recent .ws-heading a{color:var(--brand);display:inline-flex;gap:4px;align-items:center;font-size:13px}
.recent .ws-heading a:hover{text-decoration:underline}
#recentList{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:8px;margin-top:6px;min-height:50px;align-items:center}
#recentList a{display:flex;align-items:center;gap:12px;border-radius:8px;padding:5px 8px;color:var(--ink)}
#recentList a:hover{background:var(--surface);color:var(--brand)}
#recentList a>span{display:grid;flex:none;place-items:center;width:40px;height:40px;color:var(--accent);background:var(--tint);border-radius:8px}
#recentList a>div{min-width:0}
#recentList b{font-weight:550;display:block;white-space:nowrap;text-overflow:ellipsis;overflow:hidden}
#recentList small{display:block;font-size:12px;color:var(--muted)}
#recentList>span{grid-column:1/-1;color:var(--muted);font-size:13px}
@media(max-height:830px){
  .overview .device-card{padding:16px;gap:9px}
  .overview .device-readings{gap:9px}
  .overview .device-card dl{padding-bottom:10px}
  .overview .device-card dl:not(.attitude){gap:5px}
}
@media(max-width:920px){
  .overview-grid{height:auto;grid-template-columns:1fr;grid-template-rows:auto}
  .overview .model-card{min-height:360px}
  #recentList{grid-template-columns:repeat(auto-fit,minmax(min(230px,100%),1fr))}
}
</style>
