<script setup>
import {FolderOpen, RotateCcw, Layers, Play, Pause, ArrowUpFromLine} from '@lucide/vue'
import Button from '../../shared/ui/Button.vue'
import '../../shared/styles/foundation.css'
import {computed, ref, shallowRef, useTemplateRef, watchEffect, onMounted, onBeforeUnmount} from 'vue'
import {useResizeObserver} from '@vueuse/core'
import {pointViewer} from '../../perception/cloud/pointViewer.js'
import {readLocalMap} from './localMap.js'

const {embedded} = defineProps({embedded: Object})
const framed = window.self !== window.top
const canvas = useTemplateRef('canvas')
const files = useTemplateRef('files')
const local = shallowRef(null)
const frame = ref(0)
const playing = ref(false)
const sliced = ref(false)
const state = ref('waiting')
const warning = ref('')
const topic = ref('')
const stats = ref('')
const sample = ref(false)
const status = computed(() => ({
  waiting: sample.value?['读取示例','正在加载示例点云…']:['等待点云', '尚未收到点云，请检查连接和 DDS 发现地址'],
  live: [sample.value ? '静态示例' : '实时接收', ''],
  stale: ['点云已中断', '已超过 2 秒未收到新帧'],
  offline: ['服务不可用', '正在重连本机服务'],
  error: ['浏览器无法绘制', '请启用 WebGL 后刷新'],
  map: ['离线地图 · 未标定', ''],
})[state.value] ?? ['正在连接', ''])

let renderer, timer, pollTimer, request, selection = 0
useResizeObserver(canvas, () => renderer?.scheduleDraw())
watchEffect(() => {
  const index = local.value ? frame.value : -1
  renderer?.seek(index, sliced.value)
})
const progress = computed(() => {
  const {poses} = local.value
  const t = (poses[frame.value].stamp_ns - poses[0].stamp_ns)/1e9
  return (frame.value+1)+' / '+poses.length+' 帧 · '+t.toFixed(2)+' s'
})
const metrics = computed(() => {
  const {poses, lio} = local.value
  const pose = poses[frame.value]
  const xyz = pose.map_T_sensor.slice(0,3).map(row => (row[3]*1000).toFixed(2))
  const stage = pose.stage === 'map' ? '建图' : '定位'
  const quality = lio && pose.stage === 'map' ? 'FAST-LIO · 机体估计位姿' : pose.rmse_m === null ? '参考原点' :
    '残差 '+(pose.rmse_m*1000).toFixed(2)+' mm · 重叠率 '+(pose.overlap*100).toFixed(2)+'%'
  return stage+' · '+quality+' ｜ XYZ ('+xyz.join(', ')+') mm'
})
function pause() {
  clearTimeout(timer)
  playing.value = false
}
function seek(index) {
  pause()
  frame.value = index
}
function advance(index) {
  const {poses} = local.value
  frame.value = index
  if (index+1 === poses.length) return pause()
  playing.value = true
  timer = setTimeout(() => advance(index+1), (poses[index+1].stamp_ns-poses[index].stamp_ns)/1e6)
}
function toggle() {
  if (playing.value) return pause()
  advance(frame.value === local.value.poses.length-1 ? 0 : frame.value)
}
function choose() {
  warning.value = ''
  files.value.click()
}
function select(event) {
  openMap(Array.from(event.target.files))
  event.target.value = ''
}
async function openMap(input) {
  const id = ++selection
  try {
    const map = input.find(f => f.name === 'map.ply')
    const trajectory = input.find(f => f.name === 'trajectory.json')
    if (input.length !== 2 || !map || !trajectory) throw Error('请同时选择 map.ply 和 trajectory.json')
    if (map.size > 64*1024**2 || trajectory.size > 16*1024**2) throw Error('地图或轨迹超过浏览器预览上限')
    const data = await readLocalMap(await map.arrayBuffer(), JSON.parse(await trajectory.text()))
    if (id !== selection) return
    stop()
    const {points, poses, lio} = data
    local.value = {poses, lio}
    const hybrid = lio && poses.at(-1).stage === 'localize'
    topic.value = hybrid ? '移动段建图 · 停稳后逐帧匹配冻结地图 · 未验证闭环' :
      lio ? '青线为机体估计轨迹 · 未验证闭环' : '青色标记为雷达位置'
    stats.value = (points.length/3).toLocaleString()+' 点 · '+(hybrid ? 'FAST-LIO + ICP' : lio ? 'FAST-LIO' : '局部 ICP')
    warning.value = ''
    state.value = 'map'
    frame.value = lio ? poses.length-1 : 0
    sliced.value = lio
    renderer.upload(points, poses)
    renderer.reset(!lio, lio)
  } catch (error) {
    if (id === selection) warning.value = error instanceof SyntaxError ? '轨迹 JSON 无法解析' : error.message
  }
}

function stop() {
  pause()
  clearTimeout(pollTimer)
  request?.abort()
}
function resume() {
  stop()
  selection++
  local.value = null
  warning.value = topic.value = stats.value = ''
  state.value = 'waiting'
  sliced.value = false
  renderer.clear()
  renderer.reset()
  request = new AbortController()
  poll(request.signal)
}
async function poll(signal, tag) {
  try {
    if (tag === undefined) {
      const response = await fetch('/api/ui', {signal: AbortSignal.any([signal, AbortSignal.timeout(5000)])})
      if (!response.ok) throw Error(response.status)
      sample.value = (await response.json()).entry === 'dashboard'
    }
    const response = await fetch('/cloud', {
      cache: 'no-store',
      headers: tag ? {'If-None-Match': tag} : {},
      signal: AbortSignal.any([signal, AbortSignal.timeout(2500)]),
    })
    if (!response.ok && response.status !== 304) throw Error(response.status)
    const source = decodeURIComponent(response.headers.get('X-Cloud-Topic') || '')
    const next = response.headers.get('X-Cloud-State')
    if (response.status === 200) {
      const points = new Float32Array(await response.arrayBuffer())
      if (signal.aborted) return
      if (points.length % 3 !== 0) throw Error('点云帧长度错误')
      renderer.upload(points)
      const sequence = response.headers.get('X-Cloud-Sequence')
      const label = decodeURIComponent(response.headers.get('X-Cloud-Frame') || '')
      const count=(points.length/3).toLocaleString()+' 点'
      stats.value = sample.value?count:[label,count,sequence&&'第 '+sequence+' 帧'].filter(Boolean).join(' · ')
      tag = response.headers.get('ETag')
    } else if (response.status === 204) {
      tag = null
      stats.value = ''
      renderer.clear()
    }
    topic.value = sample.value&&source==='demo/stairs'?'台阶示例':source
    if (next) state.value = next
    if (sample.value && response.status === 200) return
  } catch {
    if (signal.aborted) return
    tag = undefined
    stats.value = ''
    renderer.clear()
    state.value = 'offline'
  }
  if (!signal.aborted) pollTimer = setTimeout(() => poll(signal, tag), 75)
}
onMounted(() => {
  try {
    renderer = pointViewer(canvas.value)
    if (!embedded) return resume()
    const file = (bytes, name) => new File([Uint8Array.from(atob(bytes), c => c.charCodeAt(0))], name)
    openMap([file(embedded.ply, 'map.ply'), file(embedded.json, 'trajectory.json')])
  } catch (error) {
    console.error(error)
    state.value = 'error'
  }
})
onBeforeUnmount(() => {
  selection++
  stop()
  renderer?.dispose()
})
</script>

<template>
  <header>
    <h1 v-if="!framed">AS2 点云</h1>
    <span id="status" role="status" :data-state="state">{{ status[0] }}</span>
    <div>
      <input id="files" ref="files" @change="select" type="file" accept=".ply,.json" multiple hidden>
      <Button size="sm" id="load" :disabled="state==='error'" @click="choose" title="同时选择 map.ply 和 trajectory.json"><FolderOpen/>导入地图</Button>
      <Button variant="outline" size="sm" id="return" :hidden="!local||!!embedded" @click="resume">退出回放</Button>
      <Button variant="outline" size="sm" id="reset" :disabled="state==='error'" @click="renderer.reset(local&&!local.lio)" type="button"><RotateCcw/>重置视角</Button>
    </div>
    <div id="warning" role="alert" :hidden="!warning">{{ warning }}</div>
    <div id="replay" v-if="local">
      <Button size="sm" id="play" @click="toggle"><Pause v-if="playing"/><Play v-else/>{{ playing ? "暂停" : "播放" }}</Button>
      <input type="range" id="frame" min="0" :max="local.poses.length-1" :value="frame" @input="seek($event.target.valueAsNumber)" aria-label="定位帧">
      <output id="progress" for="frame">{{ progress }}</output>
      <Button variant="outline" size="sm" id="top" @click="renderer.top()"><ArrowUpFromLine/>俯视</Button>
      <Button variant="outline" size="sm" id="slice" :hidden="!local.lio" @click="sliced=!sliced"><Layers/>{{ sliced ? "显示顶面" : "隐藏顶面" }}</Button>
      <div id="metrics">{{ metrics }}</div>
    </div>
  </header>
  <main>
    <canvas id="cloud" ref="canvas" @pointerdown="renderer?.press($event)" @pointermove="renderer?.move($event)"
            @lostpointercapture="renderer?.release()" @wheel.prevent="renderer?.wheel($event)"
            @keydown="renderer?.keydown($event)" tabindex="0" aria-label="三维点云，拖动或使用方向键旋转，滚轮或加减键缩放"></canvas>
    <p id="notice" :hidden="!status[1]">{{ status[1] }}</p>
  </main>
  <footer>
    <span id="topic">{{ topic }}</span>
    <span id="stats">{{ stats }}</span>
    <span id="legend" aria-label="坐标轴，X 红，Y 绿，Z 蓝">
      坐标轴 <b class="x">X</b> <b class="y">Y</b> <b class="z">Z</b> · m
    </span>
  </footer>
</template>

<style>
  :root {
    --panel:#232a35;--ink:#ebeff6;--tint:#203454;--accent:#91bdff;--edge:#384151;
    color-scheme: dark; font: 14px/1.5 var(--ui-font); background: #111b2b; color: #e7edf8; }
  * { box-sizing: border-box; }
  body { margin: 0; min-height: 100dvh; display: grid; grid-template-rows: auto minmax(0, 1fr) auto; }
  header, footer { display: flex; align-items: center; justify-content: space-between; gap: 8px 22px; flex-wrap: wrap; padding: 9px clamp(14px, 1.55vw, 24px); background: #171b22; }
  header { border-bottom:1px solid var(--edge); padding-block:12px; }
  header #status { border-radius:16px; padding:4px 11px; background:var(--panel); }
  header #replay { border-top:1px solid var(--edge); padding-top:10px; }
  header #replay #metrics:empty { display:none; }
  header #replay #metrics { color:#a2afc2; font-size:12px; }
  h1 { font-size: 18px; margin: 0; font-weight: 650; white-space: nowrap; }
  header div, #replay { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
  [hidden] { display: none !important; }
  #replay { width: 100%; font-size: 13px; font-variant-numeric: tabular-nums; }
  #frame { flex: 1 1 120px; min-width: 80px; accent-color: #78d7b6; }
  #metrics { width: 100%; color: #c3dfed; line-height: 1.6; }
  #warning { color: #ffd59a; width: 100%; }
  @media(max-width: 600px) { header div { gap: 6px; } button { padding: 0 8px; } }
  #status { display: flex; align-items: center; gap: 7px; }
  #status::before { content: ""; width: 8px; height: 8px; border-radius: 50%; background: #efbf7c; }
  #status[data-state="live"]::before { background: #78d7b6; }
  #status[data-state="error"]::before, #status[data-state="stale"]::before { background: #f29e98; }
  #status { margin-right:auto;font-size:13px }
  #warning { font-size:13px;overflow-wrap:anywhere }
  :focus-visible { outline: 2px solid #7edadb; outline-offset: -2px; }
  main { position: relative; min-height: 260px; display: grid; }
  canvas { position: absolute; width: 100%; height: 100%; touch-action: none; cursor: grab; }
  canvas:active { cursor: grabbing; }
  #notice { margin: auto; z-index: 1; max-width: 85%; pointer-events: none; padding: .6em .9em; background: #172337; color: #ebd4ae; }
  footer { border-top: 1px solid #36465a; color: #bcc9d9; font-size: 12px; font-variant-numeric: tabular-nums; }
  #topic { overflow-wrap: anywhere; }
  #legend { white-space: nowrap; margin-left:auto }
  #progress { min-width:155px;text-align:right }
  .x { color: #f3a0a6; } .y { color: #95debb; } .z { color: #9bc4ff; }
</style>
