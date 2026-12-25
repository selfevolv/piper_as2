import {computed, ref, useTemplateRef, watchEffect} from 'vue'
import {useEventListener, useDocumentVisibility} from '@vueuse/core'
import {useRtc} from './rtc'

export function useVideo(connected, localStream) {
  const rtc = useRtc()
  const video = useTemplateRef('video')
  const visible = ref(false)
  const state = ref('')
  const leaving = ref(false)
  const visibility = useDocumentVisibility()
  const status = computed(() => !connected.value ? '未连接' :
    ({online:'实时', offline:'等待画面', stale:'画面停滞'})[state.value] || '连接中')
  useEventListener(window, 'pagehide', () => { leaving.value = true })
  useEventListener(window, 'pageshow', () => { leaving.value = false })
  const active = computed(() => connected.value && (localStream?.value || rtc.connected) && !leaving.value && visibility.value !== 'hidden')
  watchEffect(cleanup => {
    if (!active.value || localStream?.value) return
    rtc.video(true)
    cleanup(() => rtc.video(false))
  })
  watchEffect(cleanup => {
    const frame = video.value
    if (!frame) return
    // A promoted tab switches streams without disconnecting from the robot.
    visible.value = false
    state.value = active.value ? 'offline' : ''
    const source = localStream?.value || rtc.videoStream
    if (!active.value || !source) return
    let timer, callback
    const stream = frame.srcObject = source
    function received() {
      if (frame.srcObject !== stream) return
      visible.value = true
      state.value = 'online'
      clearTimeout(timer)
      timer = setTimeout(() => { state.value = 'stale' }, 550)
    }
    function next() {
      if (frame.srcObject !== stream) return
      received()
      callback = frame.requestVideoFrameCallback(next)
    }
    if (frame.requestVideoFrameCallback) callback = frame.requestVideoFrameCallback(next)
    else frame.ontimeupdate = () => { if (!frame.paused && frame.readyState >= 2) received() }
    frame.onloadeddata = received
    cleanup(() => {
      clearTimeout(timer)
      if (callback != null) frame.cancelVideoFrameCallback(callback)
      frame.onloadeddata = frame.ontimeupdate = frame.srcObject = null
    })
  })
  return {video, visible, state, status}
}
