<script setup>
import Button from '../../shared/ui/Button.vue'
import {Gamepad2,Joystick,AudioLines} from '@lucide/vue'
import {computed, inject, nextTick, onBeforeUnmount, onMounted, ref, useTemplateRef, watch, watchEffect} from 'vue'
import {pageTitles, SvgIcon} from '../../app/workspace'
import CameraPane from '../../shared/components/CameraPane.vue'
import DeviceLink from '../../communication/device/DeviceLink.vue'
import DiagnosticsButton from '../../communication/diagnostics/DiagnosticsButton.vue'
import ViewDeck from '../../shared/components/ViewDeck.vue'
import Environment from '../../shared/components/Environment.vue'
import TaskStatus from '../../data/capture/TaskStatus.vue'
import ControlPanel from './ControlPanel.vue'
import ControlTools from './ControlTools.vue'
import ControlStatus from './ControlStatus.vue'
import ControlKey from '../input/ControlKey.vue'
import CommandSpeed from './CommandSpeed.vue'
import Shortcuts from '../input/Shortcuts.vue'
import Keyboard from '../input/Keyboard.vue'
import {useVrDrive} from '../quest/desktop/useVrDrive'

const layout = inject('layout')
const bench = inject('bench',null)
const live = inject('live')
const controls = inject('controls')
const {panel, data, low, valid, degrees, age, interruptions, ready, warning, toggleControl} = live
const {control, sticks, layoutLocked} = controls
const {state:vr} = useVrDrive(live,controls)
const connected = computed(() => live.connected)
const views = [{id:'camera',label:'前置相机'},{id:'model',label:'三维姿态'}]
const showModel = ref(true), hud = ref(true)
const foldLabel = computed(() => layout.folded ? '展开导航' : '收起导航')
const padLabel = computed(() => sticks.state.selected === null ? '启用手柄' : '停用手柄')
const rigHost = useTemplateRef('rigHost')
const page=ref('')
const pages={body:'机身调节与阻尼',shortcuts:'语音、灯光与组合键',speed:'高级设置',metrics:'姿态与通信'}
const back=useTemplateRef('back')
let homeScroll=0,trigger
function openPage(id){
  if(id&&!page.value){
    homeScroll=side.value.scrollTop
    trigger=document.activeElement
  }
  const keyboardFocus=document.activeElement?.matches(':focus-visible')
  page.value=id
  nextTick(()=>{
    if(!side.value)return
    side.value.scrollTop=id?0:homeScroll
    const focus=id?back.value:trigger
    if(focus?.isConnected&&(id!=='body'||keyboardFocus))focus.focus({preventScroll:true})
  })
}
watch(()=>control.poseMode,pose=>{if(pose&&page.value==='speed')openPage('')})
watch(connected,on=>{if(!on&&page.value==='metrics')openPage('')})
watch(()=>control.grouped,grouped=>{if(!grouped&&page.value==='body')openPage('')})
const side = useTemplateRef('side')
const source = ref('')

function angle(index) {
  const value = data.value.state?.rpy_deg?.[index]
  return Number.isFinite(value) ? value.toFixed(1) + '°' : '—'
}

const lifetime = new AbortController()
let twin
watch(()=>layout.theme, async theme=>{
  const rig=await twin
  if(!lifetime.signal.aborted)rig?.setDark(theme==='dark')
})
async function resetView() {
  const rig = await twin
  rig?.reset()
}
onMounted(() => {
  watchEffect(async cleanup => {
    const current = data.value
    if (current.warning && !current.connected && !page.value) side.value.scrollTop = 0
    if (!showModel.value) return
    let stale = false
    cleanup(() => { stale = true })
    twin ??= import('./driveTwin').then(async module => {
      const rig=await module.init(lifetime.signal, source, rigHost.value)
      rig?.setDark(layout.theme==='dark')
      return rig
    })
      .catch(() => { source.value = '模型不可用' })
    const rig = await twin
    if (!stale) rig?.update(current)
  })
})
onBeforeUnmount(() => lifetime.abort())
</script>

<template>
<div id="driver">
  <div id="drive-top" class="platform-head">
    <Button size="icon-sm" variant="ghost" class="ws-tool" type="button" id="rail-toggle" :aria-label="foldLabel" :title="foldLabel" :aria-expanded="!layout.folded" @click="layout.folded = !layout.folded">
      <SvgIcon name="fold" :size="18"/>
    </Button>
    <h1>{{ pageTitles.operate }}</h1>
    <Environment v-if="bench"/>
    <div class="fill"></div>
    <TaskStatus v-if="bench"/>
    <div id="drive-layout"></div>
    <DiagnosticsButton v-if="bench"/>
    <DeviceLink :locked="!!(panel.lease || panel.pending || data.stop_pending)" @changed="live.poll"/>
  </div>
  <div class="drive-tools">
    <div id="drive-tools-slot"><ControlTools/></div>
  </div>
  <div id="drive-stage">
    <ViewDeck class="drive-deck" storage-key="drive" :views="views" default-layout="vertical" toolbar="#drive-layout"
              @visibility-change="showModel = $event.includes('model')">
      <template #camera="{visible}">
        <CameraPane bare :connected="connected && visible"/>
      </template>
      <template #model>
        <div id="drive-model">
          <div ref="rigHost" id="rig-view"></div>
          <span v-if="source" id="rig-source" class="viewLabel" role="status">{{ source }}</span>
        </div>
      </template>
      <template #model-tools>
        <Button variant="ghost" size="icon-sm" type="button" id="hud-toggle" title="姿态读数" aria-label="姿态读数" :aria-pressed="hud" @click="hud = !hud">
          <svg viewBox="0 0 24 24"><path d="M2 12q10-16 20 0-10 16-20 0M9 12a3 3 0 1 0 6 0 3 3 0 1 0-6 0"/></svg>
        </Button>
        <Button variant="ghost" size="icon-sm" id="rig-reset" @click="resetView" type="button" title="重置视角" aria-label="重置视角">
          <SvgIcon name="reset" :size="18"/>
        </Button>
      </template>
    </ViewDeck>
    <div id="hud" :hidden="!connected || !hud">
      <span>横滚 <b id="hud-roll">{{ angle(0) }}</b></span>
      <span>俯仰 <b id="hud-pitch">{{ angle(1) }}</b></span>
      <span>偏航 <b id="hud-yaw">{{ angle(2) }}</b></span>
    </div>
    <div id="sticks" :hidden="!sticks.state.visible">
      <div v-for="index in [0,1]" :key="index" :data-stick="index"
        @pointerdown="sticks.start" @pointermove="sticks.move" @pointerup="sticks.end"
        @pointercancel="sticks.lost" @lostpointercapture="sticks.lost" @contextmenu.prevent>
        <span></span><b>{{ !index ? '原生左摇杆' : '原生右摇杆' }}</b>
      </div>
    </div>
    <div id="keyboard-tray"><Keyboard/></div>
  </div>
  <div class="drive-side">
    <section id="live" :hidden="!connected" aria-label="控制授权" :data-connected="connected" :data-armed="live.enabled"
      :data-paused="!!data.paused" :data-retrying="!!data.retrying">
      <div class="live-actions" id="access-controls" :hidden="!connected">
        <div class="access-row">
          <label id="consent-label" :hidden="!connected || !!panel.lease">
            <input type="checkbox" id="consent" v-model="panel.consent" :disabled="!ready || !!panel.lease || !!panel.pending">已确认周围安全
          </label>
          <span class="access-state" :hidden="!panel.lease">
            <svg viewBox="0 0 24 24" aria-hidden="true"><rect x="5" y="10" width="14" height="11" rx="2.5"/><path d="M8 10V7a4 4 0 0 1 8 0M12 14v3"/><path class="lock-bar" d="M16 7v3"/></svg>
            <span id="permission" role="status">{{ !panel.lease ? '控制已锁定' : panel.current.paused ? '控制已保留 · 动作暂停'
                : panel.current.seat_only ? '仅限退出坐姿' : '真机控制已启用' }}</span>
          </span>
          <Button size="sm" type="button" id="enable" @click="toggleControl()" :hidden="!connected" :disabled="!!panel.pending || (!panel.lease && (!ready || !panel.consent))">
            {{ panel.pending ? '授权中…' : panel.lease ? '结束控制' : panel.current.check_sit ? '授权退出坐姿' : '启用控制' }}
          </Button>
        </div>
      </div>
    </section>
    <div v-if="page" class="drive-page-title" :data-page="page">
      <button type="button" ref="back" aria-label="返回运动遥控" @click="openPage('')"><SvgIcon name="back" :size="18"/></button>
      <h2>{{pages[page]}}</h2>
    </div>
    <div class="drive-scroll" ref="side">
    <div v-show="!page" class="drive-pad-title">
      <h2>运动遥控</h2>
      <small v-if="data.manualCBF">手动 CBFKit · {{ data.manualCBF }} · 仅方向键</small>
      <Button size="icon-sm" variant="ghost" v-if="!data.manualCBF" id="stick-toggle" class="icon-btn" type="button" aria-label="虚拟摇杆" title="原生四轴摇杆，速度和模式由设备决定" :aria-pressed="sticks.state.visible" :disabled="sticks.state.blocked" @click="sticks.toggle">
        <Joystick aria-hidden="true"/>
      </Button>
      <Button size="icon-sm" variant="ghost" v-if="!data.manualCBF" id="pad-toggle" class="icon-btn" type="button" :aria-label="padLabel" :title="padLabel" :aria-pressed="sticks.state.selected !== null" :disabled="sticks.state.blocked" @click="sticks.togglePad" :hidden="!sticks.state.available">
        <Gamepad2 aria-hidden="true"/>
      </Button>
    </div>
    <ControlPanel :page="page"/>
    <nav class="drive-pages" :class="{shortcuts:!page}" v-show="!page||page==='speed'" aria-label="遥控设置">
      <Button size="sm" variant="ghost" v-show="!page&&control.grouped" type="button" @click="openPage('body')"><SvgIcon name="dog" :size="18"/>{{pages.body}}</Button>
      <Button size="sm" variant="ghost" v-show="!page" type="button" @click="openPage('shortcuts')"><AudioLines aria-hidden="true"/>{{pages.shortcuts}}</Button>
      <div v-if="!control.poseMode" class="motionPad">
        <CommandSpeed :panel="page==='speed'" @edit="openPage($event?'speed':'')"/>
      </div>
      <Button size="sm" variant="ghost" v-show="!page&&connected" type="button" @click="openPage('metrics')"><SvgIcon name="pulse" :size="18"/>{{pages.metrics}}</Button>
    </nav>
    <div v-show="page==='shortcuts'"><Shortcuts/></div>
    <section class="extra" id="instruments" v-show="page==='metrics'&&connected" aria-label="姿态与通信">
      <div id="telemetry" :hidden="!connected">
    <table aria-label="运动状态与底层 IMU 姿态">
      <thead><tr>
        <th scope="col">姿态数据</th>
        <th scope="col"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M3 14 21 10M6 9a7 7 0 0 1 11-3m-3 .5 3-.5-.3-3M18 15a7 7 0 0 1-11 3.5m3-1-3 1 .5 3"/></svg>横滚</th>
        <th scope="col"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M3 18h18M3 18 18 5M13 18a10 10 0 0 0-2.4-6.5M17 10l1-5-5 .2"/></svg>俯仰</th>
        <th scope="col"><svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="9"/><path d="m16 7-2.2 7L8 17l2-7Z"/></svg>偏航</th>
      </tr></thead>
      <tbody>
        <tr><th scope="row">运动状态<small id="freshness" v-text="age(data.age_ms)"></small></th><td id="sport-roll" v-text="degrees(data.state?.rpy_deg?.[0])"></td><td id="sport-pitch" v-text="degrees(data.state?.rpy_deg?.[1])"></td><td id="sport-yaw" v-text="degrees(data.state?.rpy_deg?.[2])"></td></tr>
        <tr><th scope="row">底层 IMU<small id="low-age" v-text="low?.paused ? '已暂停' : age(low?.age_ms)"></small></th><td id="low-roll" v-text="degrees(valid ? low.rpy_deg?.[0] : null)"></td><td id="low-pitch" v-text="degrees(valid ? low.rpy_deg?.[1] : null)"></td><td id="low-yaw" v-text="degrees(valid ? low.rpy_deg?.[2] : null)"></td></tr>
      </tbody>
    </table>
    <dl class="telemetry-counts">
      <div><dt>运动频率</dt><dd id="sport-rate" v-text="panel.sportRate"></dd></div>
      <div><dt id="low-source" title="WebRTC">底层频率</dt><dd id="low-rate" v-text="panel.lowRate"></dd></div>
      <div><dt>关节读数</dt><dd id="joint-count" v-text="valid && low.joint_positions != null ? low.joint_positions + '/12' : '—'"></dd></div>
      <div><dt>近 60 秒中断</dt><dd id="sport-interruptions" v-text="interruptions"></dd></div>
    </dl>
  </div>
    </section>
    </div>
    <div class="motionPad drive-stop"><ControlKey code="Space" id="brake"/></div>
  </div>
  <div class="drive-bottom">
    <div id="drive-state"><ControlStatus/></div><div class="fill"></div>
    <div v-if="control.vr" class="ws-switch" id="vr-layout" role="group" aria-label="VR 操作方式">
      <Button size="sm" variant="ghost" type="button" :disabled="layoutLocked" :aria-pressed="vr.layout==='single'" @click="vr.layout='single'" title="左手柄控制机器狗，短按左杆切提示，长按左杆复位镜头">单臂</Button>
      <Button size="sm" variant="ghost" type="button" :disabled="layoutLocked" :aria-pressed="vr.layout==='dual'" @click="vr.layout='dual'" title="左右手柄共同控制机器狗，短按右杆切提示，长按右杆复位镜头">双臂</Button>
    </div>
    <span v-if="control.vr" id="vr-status" role="status">{{vr.link}}{{vr.connected?' · '+vr.input:''}}</span>
    <Button size="sm" variant="ghost" id="metrics" type="button" aria-controls="instruments" @click="openPage('metrics')" :hidden="!connected">运动反馈 <span id="frame-age">{{ data.age_ms == null ? '—' : data.age_ms + ' ms' }}</span></Button>
  </div>
  <p id="live-warning" role="alert">{{ warning }}</p>
</div>
</template>

<style scoped>
#driver .drive-pages.shortcuts{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:6px;border-top:1px solid var(--edge);padding-top:12px}
#driver .drive-pages.shortcuts>button,#driver .drive-pages.shortcuts :deep(#edit-speeds){
  height:auto;min-height:36px;padding:5px 8px;gap:7px;background:var(--pad-soft);border-radius:8px;white-space:normal;text-align:left
}
#driver .drive-pages.shortcuts>button:after,#driver .drive-pages.shortcuts :deep(#edit-speeds:after){display:none}
#driver .drive-pages.shortcuts>button:enabled:hover,#driver .drive-pages.shortcuts :deep(#edit-speeds:enabled:hover){background:var(--pad-hover)}
#driver .drive-pad-title button[aria-pressed=true]{background:var(--tint);color:var(--accent)}
</style>
