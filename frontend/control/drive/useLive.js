import {computed, watch, shallowReactive, onBeforeUnmount, onMounted} from 'vue'
import {useEventListener} from '@vueuse/core'
import {useRtc} from '../../communication/webrtc/rtc'
import {liveActivity} from '../../data/replay/activities'

export function useLive() {
  const rtc = useRtc()
  const activity = liveActivity()
  let disposed = false
  let ui, polling = false, epoch = 0
  const panel = shallowReactive({lease:'', current:{}, pending:'', feedback:'', consent:false})
  let inputEpoch = 0
  let background = false, resetInput = false
  let stopRevision = 0, stopTimer
  const headers = () => ({...(rtc.tab ? {'X-AS2-Tab':rtc.tab} : {}), 'X-AS2-Lease': panel.lease, 'X-AS2-Time': String(Date.now()),
    'X-AS2-Input-Epoch': String(inputEpoch)})
  const focused = () => !document.hidden && document.hasFocus()

  async function post(path, data = {}, timeout = 1500) {
    const {response, result} = await ui.request(path, {
      method: 'POST', headers: {'Content-Type': 'application/json',
        ...(path === '/live/status' && background ? {'X-AS2-Background': '1'} : {}),
        ...(path === '/live/status' && resetInput ? {'X-AS2-Reset-Input': '1'} : {})},
      body: JSON.stringify(data),
      keepalive: path === '/live/disable' || path === '/live/pause',
    }, timeout, '')
    if (!response.ok) throw new Error(result.error || '请求失败')
    return result
  }

  function telemetry() {
    const data = computed(() => panel.current)
    const low = computed(() => data.value.lowstate)
    const valid = computed(() => !low.value?.paused && low.value?.fresh)
    const degrees = v => Number.isFinite(v) ? v.toFixed(2) + '°' : '—'
    const age = ms => ms == null ? '—' : ms + ' ms 前'
    const interruptions = computed(() => {
      const gaps = data.value.timing?.interruptions_60s
      return data.value.connected && Number.isFinite(gaps) ? gaps + ' 次' : '—'
    })
    return {data, low, valid, panel, degrees, age, interruptions}
  }

  // Measure between distinct frame arrivals. A slow stream can span several polls.
  function rateMeter(windowMs) {
    const samples = []
    return (frames, age, source, stale) => {
      const available = source && Number.isFinite(age) && frames > 0
      if (!available || stale) {
        samples.length = 0
        return available ? '0 Hz' : '—'
      }
      const time = performance.now() - age
      const last = samples.at(-1)
      if (last && (last.source !== source || frames < last.frames || time - last.time > windowMs)) {
        samples.length = 0
      }
      if (!samples.length || frames > last.frames) {
        samples.push({time, frames, source})
        while (samples.length > 1 && time - samples[0].time > windowMs) samples.shift()
      }
      const first = samples[0]
      const elapsed = samples.at(-1).time - first.time
      if (elapsed < 200) return '—'
      return Number(((frames - first.frames) * 1000 / elapsed).toFixed(1)) + ' Hz'
    }
  }

  const sportRate = rateMeter(2000), lowRate = rateMeter(5000)
  function updateStatus(data) {
    panel.current = shallowReactive(data)
    ui.applyResult(data)
    const low = data.lowstate
    const device = data.connected && data.ip
    const source = device && !low?.paused && device + '/' + (low?.source || 'webrtc')
    panel.sportRate = sportRate(data.sport_frames, data.age_ms, device, data.age_ms > 650)
    panel.lowRate = lowRate(low?.frames, low?.age_ms, source, !low?.fresh)
  }

  const connected = computed(() => Boolean(panel.current.connected))
  const ready = computed(() => connected.value && panel.current.can_enable &&
    !panel.current.warning && !panel.current.stop_pending)
  const connection = computed(() => {
    const {current, lease} = panel
    return current.retrying ? '正在重试' : !connected.value ? '未连接'
      : current.paused ? '已连接 · 动作暂停' : lease ? (current.seat_only ? '仅限退出坐姿' : '控制已启用') : '已连接 · 已锁定'
  })
  const warning = computed(() => {
    const {current, feedback} = panel
    const pausedInput = current.paused && !current.stop_pending && !current.retrying
    return pausedInput ? '' : current.warning || (current.stop_pending ? '正在停止移动' : feedback)
  })

  function lock(wait = false) {
    ++epoch
    background = false
    resetInput = false
    if (panel.current.paused) panel.current.paused = false
    panel.consent = false
    if (panel.lease) {
      ui.cancelInput()
      ui.resetDriveSpeed()
      const disabled = post('/live/disable').catch(error => {ui.showNotice('锁定请求无回执，请确认设备已停止。');if(wait === true)throw error})
      panel.lease = ''
      activity.finish(!panel.current.connected || panel.current.retrying)
      return disabled
    }
    return Promise.resolve()
  }

  function pause(interrupted = true) {
    if (panel.pending === 'enable') ++epoch
    if (!panel.lease || background) return
    ++epoch
    background = true
    panel.current.paused = true
    ui.cancelInput()
    // Repeat the cancellation with the next poll in case the
    // browser suspended this request. Both target the same input epoch.
    resetInput = true
    post('/live/pause').catch(() => {})
    activity.finish(interrupted)
  }

  function handoff() {
    // Invalidate outstanding polls and retire the old input epoch. A delayed
    // pause cannot cancel new gestures because the server matches both IDs.
    if (!panel.lease) {
      lock()
      ui.cancelInput()
      return
    }
    pause(false)
    resume()
  }

  function resume() {
    if (!background || !focused()) return
    ++epoch
    background = false
    poll()
  }

  function trackStop() {
    // Discard polls started before the stop was accepted by the console.
    ++stopRevision
    panel.current.stop_pending = true
  }

  async function poll() {
    if (disposed || polling || panel.pending || document.hidden) return
    clearTimeout(stopTimer)
    polling = true
    const generation = epoch
    const revision = stopRevision
    try {
      const data = await post('/live/status', {}, 900)
      if (generation !== epoch || revision !== stopRevision) return
      resetInput = false
      if (background && panel.lease && data.armed) data.paused = true
      updateStatus(data)
      if (panel.lease && (data.paused || data.armed)) {
        const nextEpoch = data.input_epoch ?? 0
        const interrupted = inputEpoch !== nextEpoch
        inputEpoch = nextEpoch
        if (interrupted || data.paused) {
          ui.cancelInput()
          activity.finish(true)
        }
      } else if (panel.lease) {
        lock()
        ui.showNotice(data.connected ? '真机控制已锁定，恢复后请重新启用。' :
          data.warning || '真机已断开，请重新连接。')
      }
      if (!data.state && !panel.lease) panel.consent = false
    } catch {
      if (generation !== epoch || revision !== stopRevision) return
      // Losing a status response does not mean WebRTC disconnected. Cancel
      // input now and let the next server response confirm tab ownership.
      updateStatus({connected: panel.current.connected, retrying: true, paused: Boolean(panel.lease),
        warning: '控制台状态暂不可用，正在重试。'})
      if (panel.lease) {
        resetInput = true
        ui.cancelInput()
      }
    } finally {
      polling = false
      if (generation !== epoch && panel.lease && !background) poll()
      else if (!disposed && panel.current.stop_pending && !panel.current.stop_failed) stopTimer = setTimeout(poll, 80)
    }
  }

  async function toggleControl() {
    if (panel.pending) return
    if (panel.lease) return lock()
    if (!focused() || !panel.consent) return
    const generation = ++epoch
    panel.pending = 'enable'
    panel.feedback = ''
    try {
      const data = await post('/live/enable', {seat_only: Boolean(panel.current.check_sit)})
      inputEpoch = 0
      panel.lease = data.lease
      if (epoch !== generation || !focused()) return lock()
      ui.focus()
    } catch (error) {
      panel.feedback = error.name === 'TimeoutError' ? '操作超时，请刷新状态。' : error.message
      ui.showNotice(panel.feedback)
    } finally {
      panel.pending = ''
      poll()
    }
  }

  let timer
  // A failed peer must retire the lease even if the next status request stalls.
  watch(() => rtc.connected, connected => {
    if (!connected) lock()
  }, {flush:'sync'})
  useEventListener(window, 'blur', () => pause())
  useEventListener(window, 'focus', resume)
  useEventListener(window, 'pagehide', lock)
  useEventListener(document, 'visibilitychange', () => document.hidden ? pause() : resume())
  onMounted(() => {
    poll()
    timer = setInterval(poll, 350)
  })
  onBeforeUnmount(() => {
    disposed = true
    clearInterval(timer)
    clearTimeout(stopTimer)
    lock()
  })

  return {
    ...telemetry(), ready, toggleControl, warning, connection,
    start(callbacks) { ui = callbacks },
    trackManual() { if (this.enabled) activity.accepted() },
    headers, lock, poll, trackStop, handoff,
    get escape() { return panel.current.escape },
    get seatOnly() { return Boolean(panel.current.seat_only) },
    get stopping() { return Boolean(panel.current.stop_pending) },
    get connected() { return Boolean(panel.current.connected) },
    get blocked() { return Boolean(panel.current.stop_pending || panel.current.paused || panel.current.retrying) },
    get canDrive() { return this.connected && this.enabled && !this.blocked && !this.seatOnly },
    get canSteer() { return this.canDrive && panel.current.can_steer },
    get shortcuts() { return panel.current.shortcuts || [] },
    get unsupportedKeys() { return panel.current.shortcut_unsupported || [] },
    get runningKey() { return panel.current.shortcut_busy },
    get enabled() { return Boolean(panel.lease && !panel.current.paused) },
  }
}
