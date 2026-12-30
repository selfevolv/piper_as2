<script setup>
import {computed, onBeforeUnmount, onMounted, ref, shallowRef, watch} from 'vue'
import {useEventListener} from '@vueuse/core'
import {sensorRequest} from '../../app/workspace'
import {useVideo} from '../../communication/webrtc/useVideo'
import {useRtc} from '../../communication/webrtc/rtc'
import {speakEnrollment} from './enrollmentVoice'

import {DialogRoot, DialogPortal, DialogOverlay, DialogContent, DialogTitle, DialogDescription, DialogTrigger, DialogClose} from 'reka-ui'
import {Plus, Search, RefreshCw, Trash2, ScanFace, Webcam, Video, X, LockKeyhole, Users, Volume2, Check} from '@lucide/vue'
import Button from '../../shared/ui/Button.vue'
import Input from '../../shared/ui/Input.vue'
import Switch from '../../shared/ui/Switch.vue'

const editing = ref(false)
const query = ref('')
const results = computed(() => people.value.filter(person =>
  person.name.toLowerCase().includes(query.value.trim().toLowerCase())))

function toggleEditor(show) {
  if (pending.value === 'save') return
  if (!show) stop()
  editing.value = show
  removing.value = null
  name.value = error.value = voiceError.value = audition.value = saved.value = ''
}

const rtc = useRtc()
const frame = shallowRef(null), socket = shallowRef(null)
const opened = ref(false)
const localStream = shallowRef(null)
const requesting = ref(false)
let requestId = 0
const {video:camera, visible, state:videoState, status:videoStatus} = useVideo(opened, localStream)
const canvas = document.createElement('canvas')
const context = canvas.getContext('2d')
const name = ref(''), pending = ref(''), error = ref(''), saved = ref('')
const voice = ref(true), voiceError = ref('')
const people = ref([]), listError = ref(''), removing = ref(null), deleting = ref(false)
const phase = computed(() => frame.value?.phase || 'preview')
const poses = {front:'看镜头', left:'向左转', right:'向右转'}
const guide = computed(() => frame.value?.guide)
const count = computed(() => frame.value?.faces.length)
const box = computed(() => count.value === 1 ? frame.value.faces[0].box : null)
const status = computed(() => {
  if (!opened.value) return '相机已关闭'
  if (videoState.value !== 'online') return videoStatus.value
  if (!frame.value) return error.value ? '视频已连接' : '正在分析画面…'
  if (!count.value) return '没有检测到人脸，请看向镜头'
  if (count.value > 1) return '请单独面对镜头'
  if (guide.value) return poses[guide.value]
  if (phase.value === 'capture') return '看镜头，保持自然'
  if (phase.value === 'verify') return '采集完成，换个角度验证'
  return '请确认框中是录入本人'
})
const score = n => Number.isFinite(n) ? n.toFixed(3) : '—'
const date = new Intl.DateTimeFormat('zh-CN', {dateStyle:'medium', timeStyle:'short'})
const steps = {preview:'准备', capture:'采集', verify:'验证'}
const audition = ref('')
async function speak(message) {
  if (!voice.value) return
  if (localStream.value) {
    const text = {start:'看镜头', left:'向左转', right:'向右转', verify:'采集完成', saved:'已保存', test:'语音测试'}
    if (window.speechSynthesis && text[message]) {
      const speech = new SpeechSynthesisUtterance(text[message])
      speech.lang = 'zh-CN'
      window.speechSynthesis.cancel()
      window.speechSynthesis.speak(speech)
    }
    return
  }
  if (!rtc.connected) return
  voiceError.value = ''
  audition.value = ''
  try {
    await speakEnrollment(message)
    if (message === 'test') audition.value = '机身已确认语音入队'
  }
  catch (err) { voiceError.value = err.message }
}

// A transient detection change must not queue speech behind the next instruction.
// Wait for the first analyzed frame so an already frontal face can skip
// the spoken front cue without queuing two commands back to back.
const awaitingPose = ref(false)
const cue = computed(() => {
  if (phase.value === 'verify') return 'verify'
  if (phase.value !== 'capture' || awaitingPose.value) return null
  return guide.value === 'front' || !guide.value ? 'start' : guide.value
})
watch(cue, message => { if (message) speak(message) })

function stop() {
  requestId++
  requesting.value = false
  if (localStream.value) {
    localStream.value.getTracks().forEach(track => track.stop())
    localStream.value = null
    window.speechSynthesis?.cancel()
  }
  socket.value?.close()
  socket.value = frame.value = null
  opened.value = false
  canvas.width = 0
  pending.value = ''
}

// Keep playback independent of inference. Only one JPEG may be in flight.
watch([videoState, socket], ([state, ws], _, cleanup) => {
  if (state !== 'online' || !ws) return
  const video = camera.value
  let callback, active = true
  function next() {
    if (active) callback = video.requestVideoFrameCallback(sample)
  }
  function sample() {
    if (!active) return
    if (ws.readyState !== WebSocket.OPEN || pending.value || ws.inflight) return next()
    if (canvas.width !== video.videoWidth || canvas.height !== video.videoHeight) {
      canvas.width = video.videoWidth
      canvas.height = video.videoHeight
    }
    context.drawImage(video, 0, 0)
    canvas.toBlob(blob => {
      if (active && blob && !pending.value && ws.readyState === WebSocket.OPEN) {
        ws.inflight = true
        ws.send(blob)
      }
      next()
    }, 'image/jpeg', .93)
  }
  next()
  cleanup(() => {
    active = false
    video.cancelVideoFrameCallback(callback)
  })
}, {flush:'post'})
watch(() => rtc.tab, () => {
  if (!opened.value || localStream.value) return
  stop()
  error.value = '设备连接已变化，本次未保存的样本已清空，请重新连接并打开相机。'
})

async function openLocal() {
  const id = ++requestId
  requesting.value = true
  error.value = ''
  try {
    const stream = await navigator.mediaDevices.getUserMedia({video:true, audio:false})
    if (id !== requestId) {
      stream.getTracks().forEach(track => track.stop())
      return
    }
    localStream.value = stream
    stream.getVideoTracks()[0].onended = () => {
      if (localStream.value !== stream) return
      stop()
      error.value = '电脑摄像头已断开'
    }
    open()
  } catch (err) {
    if (id === requestId) error.value = err.name === 'NotAllowedError'
      ? '请在浏览器的网站权限中允许使用摄像头。' : '无法使用电脑摄像头，请检查设备是否被占用。'
  } finally {
    if (id === requestId) requesting.value = false
  }
}

function open() {
  opened.value = true
  error.value = saved.value = voiceError.value = ''
  const ws = new WebSocket(`${location.protocol==='https:'?'wss':'ws'}://${location.host}/api/faces/enroll`)
  socket.value = ws
  ws.onopen = () => { if (socket.value === ws) ws.send(localStream.value ? 'local-camera' : rtc.tab) }
  ws.onclose = () => {
    if (socket.value !== ws) return
    error.value ||= '本机分析连接已断开，请关闭相机后重新打开。'
    socket.value = frame.value = null
    pending.value = ''
  }
  ws.onmessage = event => {
    if (socket.value !== ws) return
    const data = JSON.parse(event.data)
    if (data.fatal) {
      error.value = data.fatal
    } else if (data.error) {
      error.value = data.error
      pending.value = ''
    } else if (data.saved) {
      editing.value = false
      query.value = ''
      saved.value = name.value.trim()
      name.value = ''
      const local = !!localStream.value
      stop()
      if (!local) speak('saved')
      refresh()
    } else {
      if (data.width) ws.inflight = false
      frame.value = data.width ? data : {...frame.value, ...data, faces:frame.value.faces}
      const expected = pending.value === 'reset' ? 'preview' : pending.value
      if (data.phase === expected) pending.value = ''
      if (data.phase === 'capture' && data.width) awaitingPose.value = false
    }
  }
}

function send(action) {
  if (pending.value || socket.value?.readyState !== WebSocket.OPEN) return
  error.value = ''
  awaitingPose.value = action === 'capture'
  pending.value = action
  socket.value.send(JSON.stringify(action === 'save' ? {action, name:name.value.trim()} : {action}))
}

async function refresh() {
  listError.value = ''
  try { people.value = await sensorRequest('/api/faces') }
  catch (err) { listError.value = err.message }
}
async function remove(person) {
  deleting.value = true
  listError.value = ''
  try {
    const result = await fetch('/api/faces/' + encodeURIComponent(person.id), {method:'DELETE'})
    if (!result.ok) throw Error((await result.json()).error || '删除失败')
    removing.value = null
    saved.value = ''
    await refresh()
  } catch (err) { listError.value = err.message }
  finally { deleting.value = false }
}
onMounted(refresh)
onBeforeUnmount(stop)
useEventListener(window, 'pagehide', stop)
</script>

<template>
  <DialogRoot :open="editing" @update:open="toggleEditor">
    <div class="face-ui library">
      <div class="line heading">
        <h2>人员库 <small>{{ people.length }}</small></h2>
        <DialogTrigger as-child><Button><Plus/>新增人员</Button></DialogTrigger>
      </div>
      <div class="line toolbar">
        <label class="search"><Search :size="16"/><Input v-model="query" type="search" aria-label="搜索姓名" placeholder="搜索姓名"/></label>
        <span v-if="saved" class="success" role="status"><Check :size="16"/>{{ saved }} 已保存</span>
        <Button variant="outline" size="icon" aria-label="刷新人员列表" title="刷新人员列表" @click="refresh"><RefreshCw/></Button>
      </div>
      <p v-if="listError" class="problem" role="alert">{{ listError }}</p>
      <div class="roster">
        <table v-if="results.length">
          <thead><tr><th>姓名</th><th>录入时间</th><th>采集帧</th><th>验证帧</th><th>平均相似度</th><th>操作</th></tr></thead>
          <tbody><tr v-for="person in results" :key="person.id">
            <td><div class="person"><b>{{ Array.from(person.name)[0] }}</b>{{ person.name }}</div></td>
            <td>{{ date.format(new Date(person.created)) }}</td><td>{{ person.samples }}</td>
            <td>{{ person.checks }}</td><td>{{ score(person.mean) }}</td>
            <td v-if="removing===person.id">
              <Button size="sm" variant="ghost" :disabled="deleting" @click="removing=null">取消</Button>
              <Button size="sm" variant="ghost" class="problem" :disabled="deleting" @click="remove(person)">确认删除</Button>
            </td>
            <td v-else><Button variant="ghost" size="icon-sm" :aria-label="'删除 '+person.name" :disabled="deleting" @click="removing=person.id"><Trash2/></Button></td>
          </tr></tbody>
        </table>
        <div v-else class="empty"><Users :size="30"/>{{ people.length ? '没有匹配的人员' : '暂无已录入人员' }}</div>
      </div>
      <p class="privacy"><LockKeyhole :size="14"/>人脸模板由当前 Windows 账户加密保存在本机</p>
    </div>
    <DialogPortal>
      <DialogOverlay class="shade"/>
      <DialogContent class="face-ui editor" @pointer-down-outside.prevent
                     @escape-key-down="pending==='save' && $event.preventDefault()">
        <div class="line">
          <DialogTitle class="title">新增人员</DialogTitle>
          <DialogClose as-child><Button variant="ghost" size="icon-sm" aria-label="关闭录入" :disabled="pending==='save'"><X/></Button></DialogClose>
        </div>
        <div class="columns">
          <div class="monitor">
            <div class="screen">
              <video ref="video" v-show="visible" autoplay muted playsinline aria-label="人脸录入实时画面"/>
              <template v-if="visible && frame?.width && videoState==='online'">
                <svg :viewBox="`0 0 ${frame.width} ${frame.height}`" aria-hidden="true">
                  <rect v-for="({box}, i) in frame.faces" :key="i" :x="box[0]" :y="box[1]" :width="box[2]" :height="box[3]"
                        fill="none" :stroke="count===1?'#55ffcb':'#ffc661'" stroke-width="2" vector-effect="non-scaling-stroke" />
                </svg>
              </template>
              <div v-if="!visible" class="placeholder">
                <ScanFace :size="54" :stroke-width="1.35"/>
                <template v-if="!opened">
                  <strong>选择摄像头</strong>
                  <Button v-if="rtc.connected" :disabled="requesting" @click="open"><Video/>AS2 前置相机</Button>
                  <Button :variant="rtc.connected?'outline':'default'" :disabled="requesting" @click="openLocal">
                    <Webcam/>{{ requesting ? '等待摄像头授权…' : '使用电脑摄像头' }}
                  </Button>
                  <span v-if="!rtc.connected">连接 AS2 后也可使用前置相机</span>
                </template>
                <span v-else>{{ videoStatus }}</span>
              </div>
            </div>
            <div v-if="opened" class="line caption">
              <strong role="status">{{ status }}</strong>
              <Button variant="outline" size="sm" :disabled="pending==='save'" @click="stop">{{ phase==='preview'?'关闭相机':'取消并关闭' }}</Button>
            </div>
            <details v-if="opened"><summary>检测详情</summary>
              <div class="metrics">
                <div>画面尺寸<b>{{ frame ? frame.width+' × '+frame.height : '—' }}</b></div>
                <div>检测人数<b>{{ count ?? '—' }}</b></div>
                <div>人脸尺寸<b>{{ box ? Math.round(box[2])+' × '+Math.round(box[3])+' px' : '—' }}</b></div>
                <div>检测分数<b>{{ score(box && frame.faces[0].score) }}</b></div>
              </div>
            </details>
          </div>
          <div class="panel">
            <div class="steps">
              <span v-for="(label, key, i) in steps" :key="key" :aria-current="key===phase?'step':undefined"><b>{{ i+1 }}</b>{{ label }}</span>
            </div>
            <label class="field">姓名<Input v-model="name" maxlength="64" autocomplete="off" placeholder="输入姓名" :disabled="pending==='save'"/></label>
            <div class="line voice">
              <label><Switch v-model="voice"/>语音提示</label>
              <Button size="sm" variant="ghost" :disabled="(!rtc.connected && !localStream) || !voice" @click="speak('test')"><Volume2/>试听</Button>
            </div>
            <p v-if="voice && voiceError" class="problem" role="alert">{{ voiceError }}</p>
            <p v-else-if="voice && audition" role="status">{{ audition }}</p>
            <div v-if="guide" class="poses">
              <span v-for="(label, key, i) in poses" :key="key" :aria-current="guide===key?'step':undefined">
                {{ i < Object.keys(poses).indexOf(guide) ? '✓ ' : '' }}{{ label }}
              </span>
            </div>
            <dl v-if="phase!=='preview'">
              <div><dt>已采集</dt><dd>{{ frame?.samples ?? 0 }} 帧</dd></div>
              <template v-if="phase==='verify'">
                <div><dt>独立验证</dt><dd>{{ frame.checks }} 帧</dd></div>
                <div><dt>当前相似度</dt><dd>{{ score(frame.similarity) }}</dd></div>
                <div><dt>平均相似度</dt><dd>{{ score(frame.mean) }}</dd></div>
                <div><dt>最低 / 最高</dt><dd>{{ score(frame.min) }} / {{ score(frame.max) }}</dd></div>
              </template>
            </dl>
            <p v-if="phase==='verify'">比较新画面与已采集的模板。相似度越高越接近，不能视为识别准确率。</p>
            <p v-else-if="guide">按自己的左右方向轻转头，采齐后自动验证。请勿中途换人。</p>
            <p v-else-if="phase==='capture'">采集期间请勿换人。</p>
            <p v-else>经本人同意后开始。正对镜头，按提示向左、向右转头。确认后由本机 Windows 账户加密保存。</p>
            <p v-if="error" class="problem" role="alert">{{ error }}</p>
            <DialogDescription class="privacy"><LockKeyhole :size="14"/>视频仅在本机分析，不保存画面</DialogDescription>
            <div class="actions">
              <Button v-if="phase!=='preview'" variant="outline" :disabled="!!pending" @click="send('reset')">清空重录</Button>
              <Button v-if="phase==='preview'" class="primary" :disabled="!!pending || !name.trim() || !box || videoState!=='online'" @click="send('capture')">开始采集</Button>
              <Button v-else-if="phase==='capture'" class="primary" :disabled="!!pending || !frame.samples" @click="send('verify')">{{ guide ? '手动结束采集' : '结束采集并验证' }}</Button>
              <Button v-else class="primary" :disabled="!!pending || !name.trim() || !frame.checks" @click="send('save')">
                {{ pending==='save'?'正在保存…':'确认保存' }}
              </Button>
            </div>
          </div>
        </div>
      </DialogContent>
    </DialogPortal>
  </DialogRoot>
</template>

<style scoped>
.poses{display:flex;gap:4px;padding:4px;border-radius:10px;background:var(--surface)}
.poses span{flex:1;text-align:center;padding:6px 0;color:var(--muted);border-radius:7px}
.poses [aria-current]{background:var(--brand);color:white;font-weight:600}
dl,dd,p{margin:0}
dl{display:grid;gap:7px}
dt,p{font-size:13px;color:var(--muted)}
dd{font-weight:600}
p{line-height:1.65;overflow-wrap:anywhere}
.library{max-width:1200px;margin:0 auto;padding:10px 4px}
.line,.person,.steps,.steps span,.privacy,.voice label,.success,.actions,dl div{display:flex;align-items:center;gap:9px}
.line,dl div,.steps{justify-content:space-between}
.heading h2,.title{display:flex;align-items:center;gap:10px;margin:0;font-size:20px;font-weight:600}
.heading small{background:var(--field);color:var(--muted);font:500 13px/23px var(--ui-font);border-radius:7px;padding:0 8px}
.toolbar{margin:24px 0 14px}
.search{position:relative;width:260px;margin-right:auto}
.search svg{position:absolute;left:12px;top:10px;color:var(--muted)}
.search :deep(input){padding-left:36px;background:var(--panel)}
.roster{overflow:auto;border:1px solid var(--edge);border-radius:12px;background:var(--panel)}
.roster :is(td,th){padding:0 18px;height:60px;border:0;white-space:nowrap}
.roster th{height:42px;background:var(--field);color:var(--muted);font-size:12px}
.roster td{border-top:1px solid var(--edge)}
.roster tbody tr:hover{background:var(--surface)}
.roster td:last-child{width:155px;color:var(--muted)}
.person{font-weight:550;max-width:260px;white-space:normal;overflow-wrap:anywhere;gap:12px}
.person b,.steps b{display:grid;place-items:center;border-radius:50%;background:var(--tint);color:var(--accent);width:32px;height:32px;flex:none}
.empty,.placeholder{display:flex;flex-direction:column;justify-content:center;align-items:center;gap:14px;color:var(--muted);min-height:230px}
.privacy{font-size:12px;color:var(--muted)}
.library .privacy{margin-top:16px}
.face-ui .problem{color:var(--danger)}
.success{color:var(--positive);overflow-wrap:anywhere}
.shade,.editor{position:fixed;z-index:1000}
.shade{inset:0;background:#03071299;backdrop-filter:blur(4px)}
.editor{left:50%;top:50%;transform:translate(-50%,-50%);width:min(980px,95vw);max-height:94vh;overflow:auto;padding:22px 26px 26px;background:var(--panel);color:var(--ink);border:1px solid var(--edge);border-radius:18px;box-shadow:0 24px 90px #0004}
.columns{display:grid;grid-template-columns:minmax(0,1fr) 304px;gap:26px;margin-top:20px}
.screen{position:relative;min-height:320px;aspect-ratio:16/10;border-radius:12px;overflow:hidden;background:#0c121d}
.screen video{object-fit:contain}
.screen video,.screen>svg,.placeholder{position:absolute;inset:0;width:100%;height:100%}
.placeholder{background:radial-gradient(ellipse at top,#233453,#101928 80%);color:#adc1e2;font-size:13px}
.placeholder strong{font-size:17px;color:white;margin-bottom:6px}
.placeholder :deep(button){width:190px}
.placeholder :deep([data-variant=outline]){color:var(--ink)}
.caption{margin:12px 0}
summary{cursor:pointer;color:var(--muted);font-size:13px}
.metrics{display:grid;grid-template-columns:repeat(4,1fr);text-align:center;font-size:12px;color:var(--muted);margin-top:12px}
.metrics b{display:block;color:var(--ink)}
.panel,.field{display:flex;flex-direction:column;gap:16px}
.field{gap:7px;font-weight:500}
.steps{font-size:13px;color:var(--muted);padding-bottom:17px;border-bottom:1px solid var(--edge)}
.steps b{width:22px;height:22px;background:var(--field);color:inherit}
.steps [aria-current]{color:var(--accent);font-weight:600}
.steps [aria-current] b{color:white;background:#2563da}
.voice label{cursor:pointer}
.actions{margin-top:auto}
.actions .primary{flex:1}
@media(max-width:800px){.columns{grid-template-columns:1fr}}
</style>
