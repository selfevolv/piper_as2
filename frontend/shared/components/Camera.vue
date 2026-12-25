<script setup>
import {Video} from '@lucide/vue'
import {ref, onMounted, onBeforeUnmount, useTemplateRef} from 'vue'
import {useEventListener} from '@vueuse/core'

const canvas = useTemplateRef('canvas')
const visible = ref(false)
const status = ref('连接中')
const state = ref('')
let staleTimer, pollTimer, request

function stale() {
  status.value = visible.value ? '画面停滞' : '等待画面'
  state.value = visible.value ? 'stale' : 'offline'
}

async function snapshot() {
  const current = request = new AbortController()
  const timeout = setTimeout(() => current.abort(), 4000)
  try {
    const response = await fetch('/api/camera/frame', {cache:'no-store', signal:current.signal, priority:'low'})
    if (!response.ok || response.headers.get('Content-Type') !== 'image/jpeg') throw Error()
    const image = await createImageBitmap(await response.blob())
    try {
      if (current.signal.aborted) return
      const frame = canvas.value
      if (frame.width !== image.width) frame.width = image.width
      if (frame.height !== image.height) frame.height = image.height
      frame.getContext('2d').drawImage(image, 0, 0)
      visible.value = true
      status.value = '实时'
      state.value = 'online'
      clearTimeout(staleTimer)
      staleTimer = setTimeout(stale, 550)
    } finally {
      image.close()
    }
  } catch {
    if (request === current) stale()
  } finally {
    clearTimeout(timeout)
    if (request === current) pollTimer = setTimeout(snapshot, 220)
  }
}

function stop() {
  clearTimeout(pollTimer)
  clearTimeout(staleTimer)
  request?.abort()
  request = null
}
function resume() {
  stop()
  if (!document.hidden) snapshot()
}
useEventListener(document, 'visibilitychange', resume)
useEventListener(window, 'pagehide', stop)
useEventListener(window, 'pageshow', resume)
onMounted(resume)
onBeforeUnmount(stop)
</script>

<template>
<section class="control-card" aria-labelledby="camera-heading">
  <div class="section-head">
    <h2 id="camera-heading">前置相机</h2>
    <span class="pill" id="camera-status" role="status" :data-state="state">{{ status }}</span>
  </div>
  <div class="camera-preview">
    <div v-if="!visible" class="empty"><Video :size="36"/></div>
    <canvas id="camera-frame" role="img" aria-label="机械狗前置相机实时画面" ref="canvas" :hidden="!visible"></canvas>
  </div>
</section>
</template>

<style scoped>
.empty{display:grid;place-content:center;justify-items:center;gap:12px;aspect-ratio:16/9;background:#101928;color:#adc1e2;border-radius:10px}
</style>
