import {computed, ref, shallowReactive, watch, onBeforeUnmount, onMounted} from 'vue'
import {useEventListener} from '@vueuse/core'
import {useShortcuts} from '../input/useShortcuts'
import {useSticks} from '../input/useSticks'
import {keyTarget, typing, useMotionInput} from '../input/useMotionInput.js'
import {modeCommands, useDeviceModes} from './useDeviceModes.js'
import {createMotionSettings, directions, keyCap, motionAxes, motionButtons} from '../input/motion.js'

export function useControls(live, config, capture = ref(false)) {
  const keyRows = [
    ['Escape', ...'1234567890'.split('').map(key => `Digit${key}`), 'Minus', 'Equal', 'Backspace'],
    ['Tab', ...'QWERTYUIOP'.split('').map(key => `Key${key}`), 'BracketLeft', 'BracketRight', 'Backslash'],
    ['CapsLock', ...'ASDFGHJKL'.split('').map(key => `Key${key}`), 'Semicolon', 'Quote', 'Enter'],
    ['ShiftLeft', ...'ZXCVBNM'.split('').map(key => `Key${key}`), 'Comma', 'Period', 'Slash', 'ShiftRight'],
    ['Space'],
  ]
  const keyNames = {
    Escape: 'Esc', Minus: '−', Equal: '=', Backspace: '⌫', Tab: 'Tab',
    BracketLeft: '[', BracketRight: ']', Backslash: '\\', CapsLock: 'Caps',
    Semicolon: ';', Quote: "'", Enter: 'Enter', ShiftLeft: 'Shift', ShiftRight: 'Shift',
    Comma: ',', Period: '.', Slash: '/',
  }
  const keyActions = {
    Escape: ['emergency-stop', live ? '停止移动' : '即停', 'gripper', 'StopMove()'],
    Digit1: ['stand-up', '站起', 'workflow', 'StandUp()'],
    Digit2: ['stand-down', '趴下', 'workflow', 'StandDown()'],
    KeyN: ['sit', '坐下', 'workflow', 'Sit(True)'],
    KeyM: ['exit-sit', '退出坐姿', 'workflow', 'Sit(False)'],
    Digit3: ['balance-stand', '平衡站立', 'workflow', 'BalanceStand()'],
    Digit4: ['recovery-stand', '恢复站立', 'workflow', 'RecoveryStand()'],
    Digit5: ['damp', '阻尼', 'gripper', 'Damp()'],
    ...Object.fromEntries([...modeCommands.values()].map(({code,command,label,sdk})=>
      [code,[command,label,'workflow',sdk+'()']])),
    ...Object.fromEntries(Object.entries(motionButtons).map(([code,{command,label,group,key}])=>
      [code,[command,label,group,key?'Move()':'StopMove()']])),
    KeyZ: ['raise-body', '高 34 cm', 'rotation', 'BodyHeight(0.34)'],
    KeyC: ['lower-body', '高 30 cm', 'rotation', 'BodyHeight(0.30)'],
    KeyR: ['body-reset', '机身复位', 'rotation', 'BalanceStand()'],
    KeyJ: ['pitch-up', '抬头', 'rotation', 'Euler()'],
    KeyL: ['pitch-down', '低头', 'rotation', 'Euler()'],
    KeyU: ['yaw-left', '机身左摆', 'rotation', 'Euler()'],
    KeyO: ['yaw-right', '机身右摆', 'rotation', 'Euler()'],
  }
  if (!live) Object.assign(keyActions, {
    KeyT: ['body-forward', '机身前移', 'rotation', 'BodyPosition()'],
    KeyG: ['body-back', '机身后移', 'rotation', 'BodyPosition()'],
    KeyF: ['body-left', '机身左移', 'rotation', 'BodyPosition()'],
    KeyH: ['body-right', '机身右移', 'rotation', 'BodyPosition()'],
    KeyI: ['roll-left', '左横滚', 'rotation', 'Euler()'],
    KeyK: ['roll-right', '右横滚', 'rotation', 'Euler()'],
  })
  const jogAxes = motionAxes.map(axis=>axis.map(key=>directions[key].command))
  const jogCommands = new Set(jogAxes.flat())
  const attitudeAxes = [['pitch-up', 'pitch-down'], ['yaw-left', 'yaw-right']]
  const attitudeCommands = new Set(attitudeAxes.flat())
  const postureNames = {
    0: '阻尼', 1: '趴下', 2: '站立', 3: '普通步态', 4: '跑步步态', 5: '攀爬步态',
    6: '左倾步态', 7: '右倾步态', 8: '前腿倒立', 9: '后腿站立', 10: '前空翻', 11: '后空翻',
    12: '恢复站立', 13: '机身高度控制', 14: '机身平移', 15: '机身姿态控制',
    16: '拜年', 17: '比心', 18: '开心', 19: '舞蹈一', 20: '舞蹈二', 21: '握手',
    22: '伸懒腰', 23: '坐姿', 24: '向前跳', 25: '俯卧撑', 26: '原地上跳',
  }

  const poseKeys = new Map([['KeyW','KeyJ'], ['KeyS','KeyL'], ['KeyA','KeyU'], ['KeyD','KeyO']])
  const control = shallowReactive({
    poseMode:false, busy:'', stopping:false, input:null, result:{allowed:new Set()},
    vr:false, live:Boolean(live), grouped:Boolean(live), pose:'normal', notice:'',
  })
  const settings = createMotionSettings(config)
  const device = live && useDeviceModes(live, control)
  const area = ref(null)
  const focus = () => area.value?.focus({preventScroll:true})
  const keys = new Map(Object.entries(keyActions).map(([code, [command, name, group, sdk]]) => [code, {
    code, command, group, key:motionButtons[code]?.key, path:motionButtons[code]?.path,
    get label() { return code === 'Escape' && live ? escapeAction().label : name },
    get sdk() { return code === 'Escape' && live ? escapeSdk.value : sdk },
    get blocked() { return isDisabled(command, this.pressed) },
    get disabled() {
      return (control.vr && command!=='stop' && command!=='emergency-stop') || this.blocked
    },
    get pressed() {
      const active = control.input
      return control.busy === command || Boolean(active && !active.stopping && [...active.inputs.values()].includes(this))
    },
  }]))
  const keyButton = code => keys.get(code)
  const cap = code => keyNames[code] || keyCap(code)
  const label = code => {
    if (control.poseMode) for (const [from, to] of poseKeys) if (code === to) return cap(from)
    return cap(code)
  }
  function slot(code) {
    if (!control.poseMode) return code
    if (attitudeCommands.has(keyButton(code)?.command)) return null
    return poseKeys.get(code) || code
  }

  const RENEW_INTERVAL_MS = live ? 90 : 120
  const TAP_SETTLE_MS = 330
  // One gesture owns all axes until its stop or return-to-center completes.
  const walking = () => control.input && !control.input.pose
  const focused = () => !document.hidden && document.hasFocus()
  const input = useMotionInput({
    press:pressDirection, release:releaseDirection, cancel:cancelInput, execute:executeCommand,
    active:()=>control.input, holdDelay:live?90:160,
    canStart:({isPrimary})=>!control.vr && !control.busy && !control.input?.stick && (!control.input || canSteer())
      && (live || (isPrimary && !input.pointers.size)),
    isPose:button=>live && attitudeCommands.has(button.command),
    cancelPose(button,id) {
      if (control.input?.pose && control.input.inputs.get(id) === button) centerAttitude()
    },
  })
  const {pointers, clearPointers} = input
  let noticeTimer
  let tokenCounter = 0

  const layoutLocked = computed(() => Boolean(pointers.size || control.input || control.busy || control.stopping || shortcuts?.pending))
  const speedLocked = computed(() => layoutLocked.value || !!live?.blocked)
  const resetOnExit = computed(() => control.poseMode && needsBodyReset())
  const modeLocked = computed(() => control.vr || speedLocked.value || Boolean(live.runningKey || live.seatOnly ||
    (resetOnExit.value && !control.result.allowed.has('body-reset'))))

  function changeMode(next) {
    if (modeLocked.value || next === control.poseMode) return
    focus()
    if (!next && needsBodyReset()) return executeCommand(keyButton('KeyR'))
    control.poseMode = next
  }

  function pickPose(name) {
    if (speedLocked.value || !control.poseMode || !Object.hasOwn(config.poses,name)) return
    control.pose = name
    focus()
  }

  function resetDriveSpeed() {
    settings.resetSpeeds()
    control.pose = 'normal'
  }

  function needsBodyReset() {
    return live.enabled && [13, 15].includes(control.result.state?.fsm_id)
  }

  const shortcuts = live && useShortcuts({live, request, showNotice, postureNames, control, bindings:config.bindings})
  const sticks = live && useSticks({
    set: setWirelessAxes,
    ready: () => !control.vr && !capture.value && control.grouped && live.canDrive &&
      !control.busy && !control.stopping && !shortcuts.pending && !shortcuts.editing &&
      !pointers.size && (!control.input || control.input.stick),
  })

  function escapeAction() {
    if (!live?.escape || !live.connected || live.blocked || walking()) {
      return {kind: 'stop', label: '停止移动'}
    }
    if (live.escape.kind === 'exit' && (!live.enabled || control.busy || shortcuts?.pending)) {
      return {kind: 'lock', label: live.enabled ? '锁定控制' : '控制已锁定'}
    }
    return live.escape
  }

  const escape = computed(escapeAction)
  const escapeSdk = computed(() => escape.value.sdk || (escape.value.kind === 'stop' ? 'StopMove()' : '保持姿态，锁定控制'))
  const posture = computed(() => {
    const {state} = control.result
    const pose = state && (postureNames[state.fsm_id] || state.fsm_name)
    if (live && state?.fsm_id === 23) {
      const labels = {entering:'坐下中', held:'坐姿', idle:'坐姿', exiting:'已请求退出坐姿', unverified:'坐姿 · 待核实'}
      return labels[state.sit_phase] || (state.process_state ? '坐姿 · 待核实' : pose)
    }
    return state ? pose + (state.process_state ? ' · 进行中' : '') : '—'
  })

  function isDisabled(command, isActive) {
    const {input, busy, poseMode, stopping} = control
    const {state, allowed} = control.result
    const motion = walking() && input
    const attitude = input?.pose && input
    const canJoin = canSteer() && jogCommands.has(command)
    let disabled = command !== 'emergency-stop'
      && (stopping || shortcuts?.pending || (motion ? command !== 'stop' && !isActive && !canJoin : Boolean(busy)))
    if (live) {
      if (command === 'emergency-stop') disabled = !live.connected || (escape.value.kind === 'lock' && !live.enabled)
      else if (command === 'stop') disabled = !live.connected
      else if (modeCommands.has(command) && (!live.canDrive || pointers.size || live.runningKey)) disabled = true
      else if (poseMode && jogCommands.has(command)) disabled = true
      else if (attitude && (attitude.reset || (!attitudeCommands.has(command) && command !== 'body-reset'))) disabled = true
      else if (command === 'exit-sit' && live.escape?.mode === 23 && (live.seatOnly || state?.process_state))
        disabled = escapeAction().kind !== 'exit' || stopping
      else if (!live.enabled || live.stopping || (!isActive && !canJoin && !allowed.has(command))) disabled = true
    }
    return Boolean(disabled)
  }

  let disposed = false
  function showNotice(message) {
    if (disposed) return
    clearTimeout(noticeTimer)
    control.notice = message
    noticeTimer = setTimeout(() => { control.notice = '' }, 7000)
  }

  async function request(path, options, timeout = 12000, prefix = live ? '/live' : '') {
    const headers = live ? {...options?.headers, ...live.headers()} : options?.headers
    const response = await fetch(prefix + path, {cache: 'no-store', ...options, headers, signal: AbortSignal.timeout(timeout)})
    return {response, result: await response.json()}
  }

  function applyResult(result) {
    control.result = {state:result.state, allowed:shallowReactive(new Set(result.allowed || []))}
  }

  function refreshState() {
    if (disposed) return
    if (live) return live.poll()
    if (!control.busy && !walking() && !control.stopping) return runCommand('status')
  }

  async function executeCommand(button, fromVR=false) {
    const command = button.command
    if (live && command === 'stop') return stopWalking()
    if (command === 'emergency-stop') return handleEscape()
    if (control.vr && !fromVR) return
    if (control.input?.pose && command === 'body-reset' && !button.disabled) {
      control.input.reset = true
      return centerAttitude()
    }
    if (command === 'exit-sit' && live?.escape?.mode === 23 && (live.seatOnly || control.result.state?.process_state))
      return handleEscape()
    if (command === 'stop') {
      if (pointers.size || walking()) cancelInput()
      if (walking()) return
    }
    if (control.busy || control.input || (fromVR ? button.blocked : button.disabled)) return
    return runCommand(command)
  }

  async function runCommand(command) {
    const status = command === 'status'
    const unavailable = '无法读取机械狗状态。'
    control.busy = command
    const report = device?.begin(command)
    try {
      const { response, result } = status ? await request('/api/status')
        : await request('/api/command/' + command, { method: 'POST' })
      if (report) return report(response.ok,result)
      if (!live) applyResult(result)
      if (!response.ok) showNotice(result.error || (status ? unavailable : '指令未完成。'))
      else if (status) return
      else if (result.confirmed) {
        if (live?.enabled && command === 'body-reset') control.poseMode = false
        if (!live) showNotice('已回读确认动作结果。')
      }
      else if (command === 'body-reset' && control.poseMode) showNotice('机身复位未确认，WASD 仍为姿态模式。')
      else if (!live && result.acknowledged) showNotice('SDK 已接受指令。')
    } catch {
      if (report) {
        applyResult({state:control.result.state})
        return report(false,{error:'未收到回执，请核对设备状态'})
      }
      applyResult({})
      showNotice(status ? unavailable : '未能确认指令结果，请刷新状态。')
    } finally {
      control.busy = ''
      if (live) live.poll()
    }
  }

  function postJSON(path, data, timeout, keepalive = false) {
    return request(path, {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify(data), keepalive,
    }, timeout)
  }

  function jogRequest(active, phase) {
    if (active.stick && phase !== 'stop') {
      return postJSON('/wireless', {token:active.token, revision:active.sequence++, axes:active.axes}, 300)
    }
    if (phase === 'steer') {
      const {token, revision, command} = active
      return postJSON('/steer', {token, revision, direction: command}, 400)
    }
    const direction = phase === 'stop' && (active.stick || active.command.includes('+')) ? 'stop' : active.command
    const body = {phase, token: active.token}
    if (live && (phase === 'start' || phase === 'tap')) body.speeds = active.speeds
    return postJSON('/api/jog/' + direction, body, 2000, phase === 'stop')
  }

  function finishMotion(active) {
    clearTimeout(active.timer)
    if (control.input !== active) return
    control.input = null
    if (!document.hidden) refreshState()
  }

  function stopMotion(active) {
    if (!active || active.stopping) return
    if (active.stick) sticks?.cancel()
    active.stopping = true
    clearPointers()
    clearTimeout(active.timer)
    jogRequest(active, 'stop').then(({ response, result }) => {
      if (live && (result.stop_pending || !response.ok)) live.trackStop()
      else if (live?.canDrive && result.acknowledged && control.input === active) {
        // A poll during a jog only allowed "stop". Use the acknowledged
        // release to restore direction keys without waiting for the next poll.
        for (const name of result.allowed || []) if (jogCommands.has(name)) control.result.allowed.add(name)
      }
      if (!response.ok) showNotice(result.error || '停止指令未确认，请检查机械狗。')
    }).catch(() => {
      if (live) live.trackStop()
      showNotice('停止指令未确认，请检查机械狗。')
    }).finally(() => finishMotion(active))
  }

  async function sendJog(active, phase) {
    if (control.input !== active || active.stopping || active.sending) return
    active.sending = true
    const revision = active.revision
    const started = performance.now()
    try {
      const { response, result } = await jogRequest(active, phase)
      active.sending = false
      if (active.stopping || control.input !== active) return
      if (!response.ok) {
        showNotice(result.error || '移动指令未确认。')
        stopMotion(active)
        return
      }
      if (result.acknowledged) live?.trackManual()
      // While the start or a renewal was in flight, keep only the latest
      // combination. Releasing the last input bypasses this path.
      if (!active.stick && active.revision !== revision) return sendJog(active, 'steer')
      const elapsed = performance.now() - started
      active.timer = phase === 'tap'
        ? setTimeout(() => finishMotion(active), TAP_SETTLE_MS)
        : setTimeout(() => sendJog(active, 'renew'), Math.max(0, (active.stick ? 50 : RENEW_INTERVAL_MS) - elapsed))
    } catch {
      if (active.stopping || control.input !== active) return
      showNotice('移动指令未确认，请刷新状态。')
      stopMotion(active)
    }
  }

  function canSteer() {
    return live?.canSteer && !control.input?.stick && control.input?.held && !control.input.stopping && !control.busy && !control.stopping && !shortcuts?.pending
  }

  function pressDirection(button, source) {
    if (control.vr) return
    if (button.disabled || control.busy || !focused()) return
    const pose = Boolean(live && attitudeCommands.has(button.command))
    if (pose && !live.canDrive) return
    if (control.input) {
      if (control.input.pose !== pose || control.input.stick || control.input.inputs.has(source)) return
      if (pose ? control.input.reset : !canSteer() || source === null) return false
      control.input.inputs.set(source, button)
    } else {
      if (pose && !control.result.allowed.has('euler-neutral')) return showNotice('当前无法使用姿态回正，请确认已更新控制台。')
      const inputs = shallowReactive(new Map([[source, button]]))
      control.input = shallowReactive(pose
        ? {pose, inputs, levels: [0, 0], profile: config.poses[control.pose]}
        : newJog(inputs,source !== null))
    }
    updateInput()
    return Boolean(control.input && !control.input.stopping)
  }

  function newJog(inputs,held) {
    return {pose:false, inputs, held, speeds:settings.speeds.value, revision:0,
      token:`${Date.now().toString(36)}-${++tokenCounter}-${Math.random().toString(36).slice(2)}`}
  }

  const byCommand = new Map([...keys.values()].map(button=>[button.command,button]))
  function moveVR(commands,held) {
    const active = control.input
    if (!commands.length) {
      if (active?.vr) stopMotion(active)
      return true
    }
    // A desktop stop retires this gesture. No new jog until the headset re-centers.
    if (Boolean(active)!==held || (active && (!active.vr || active.stopping))) return false
    if (active?.command===commands.join('+')) return true
    if (active && !canSteer()) return false
    const inputs = new Map()
    for (const command of commands) {
      const button = byCommand.get(command)
      if (!jogCommands.has(command) || !button || button.blocked) return false
      inputs.set('vr:'+command,button)
    }
    if (active) active.inputs = inputs
    else control.input = shallowReactive({...newJog(inputs,true),vr:true})
    updateInput()
    return Boolean(control.input && !control.input.stopping)
  }

  function releaseDirection(source) {
    if (!control.input || control.input.stick || control.input.stopping || !control.input.inputs.delete(source)) return
    if (walking() && (!control.input.inputs.size || !canSteer())) return stopMotion(control.input)
    updateInput()
  }

  function updateInput() {
    const axes = control.input.pose ? attitudeAxes : jogAxes
    const held = new Set(Array.from(control.input.inputs.values(), button => button.command))
    if (axes.some(axis => axis.every(name => held.has(name)))) {
      showNotice(control.input.pose ? '姿态方向相反，已取消组合并请求回正。' : '方向相反，已请求停止。请松开后重新按键。')
      return control.input.pose ? centerAttitude() : stopMotion(control.input)
    }
    if (control.input.pose) return syncAttitude(control.input)
    const direction = axes.flat().filter(name => held.has(name)).join('+')
    if (direction === control.input.command) return
    const phase = control.input.command ? 'steer' : control.input.held ? 'start' : 'tap'
    if (phase === 'steer') control.input.revision++
    clearTimeout(control.input.timer)
    control.input.command = direction
    sendJog(control.input, phase)
  }

  function setWirelessAxes(axes) {
    const active = control.input
    if (!axes.length) {
      if (active?.stick) stopMotion(active)
      return true
    }
    if (active) {
      if (!active.stick || active.stopping) return false
      active.axes = axes
      return true
    }
    control.input = shallowReactive({
      stick:true, inputs:new Map(), axes, sequence:0,
      token:`${Date.now().toString(36)}-${++tokenCounter}-${Math.random().toString(36).slice(2)}`,
    })
    sendJog(control.input, 'start')
    return true
  }

  function centerAttitude() {
    if (!control.input?.pose) return
    control.input.inputs.clear()
    syncAttitude(control.input)
  }

  // Fixed angular increments on both press and release. Never catch up with a burst.
  function nextLevel(current, goal, step) {
    const delta = goal - current
    return Math.abs(delta) <= step ? goal : Math.round((current + Math.sign(delta) * step) * 100) / 100
  }

  async function syncAttitude(active) {
    if (control.input !== active || active.sending) return
    if (!live.canDrive || !focused()) return cancelInput()
    if (active.reset) {
      clearTimeout(active.timer)
      control.input = null
      const reset = keyButton('KeyR')
      if (reset.disabled) return showNotice('暂时无法退出姿态，请待状态恢复后按 R。')
      return executeCommand(reset)
    }
    if (active.timer) return
    const {step, limit, interval} = active.profile
    const held = new Set(Array.from(active.inputs.values(), button => button.command))
    const target = attitudeAxes.map(([first, second], i) => {
      const sign = held.has(first) ? 1 : held.has(second) ? -1 : 0
      return i === 0 ? -sign : sign
    })
    const goals = target.map(v => Math.round(v * limit * 100) / 100)
    if (goals.every((goal, i) => goal === active.levels[i])) {
      if (!active.inputs.size) {
        control.input = null
        live.poll()
      }
      return
    }
    // Sample the latest target at send time. Never queue intermediate input
    // or increase the step size to compensate for a slow acknowledgement.
    const wait = (active.nextAt ?? 0) - performance.now()
    if (wait > 0) {
      active.timer = setTimeout(() => {
        active.timer = null
        active.nextAt = 0
        syncAttitude(active)
      }, wait)
      return
    }
    const levels = goals.map((goal, i) => nextLevel(active.levels[i], goal, step))
    active.sending = true
    active.nextAt = performance.now() + interval
    try {
      const {response, result} = await postJSON('/attitude', {pitch: levels[0], yaw: levels[1]}, 1200)
      if (control.input !== active) return
      if (!response.ok || !result.acknowledged) throw Error(result.error || '姿态指令未确认')
      active.levels = levels
      active.sending = false
      syncAttitude(active)
    } catch (error) {
      if (control.input !== active) return
      control.input = null
      showNotice((error.message || '姿态指令未确认') + '，请检查姿态，必要时按 R 复位。')
      live.poll()
    }
  }

  function cancelInput() {
    sticks?.cancel()
    shortcuts?.cancel()
    if (control.input?.pose) {
      clearTimeout(control.input.timer)
      control.input = null
    }
    clearPointers()
    if (walking()) stopMotion(control.input)
  }

  function stopWalking() {
    sticks?.cancel()
    if (control.input?.pose) return centerAttitude()
    if (control.input) return cancelInput()
    if (live.escape && live.escape.kind !== 'stop' && !live.stopping && ![6,7,8,9].includes(control.result.state?.fsm_id)) {
      cancelInput()
      showNotice(control.result.state?.fsm_id === 23 ? '空格只停止行走，退出坐姿请用 Esc 或 M。' : '当前没有行走指令，保持原姿态。')
      return
    }
    return stopImmediately()
  }

  async function handleEscape() {
    const action = escapeAction()
    if (action.kind === 'stop') return stopImmediately()
    if (!live.enabled || control.stopping) return
    cancelInput()
    if (action.kind === 'lock') {
      live.lock()
      showNotice('控制已锁定，未切换姿态。正在执行的动作可能继续。')
      return
    }
    if (!focused()) return
    const limited = live.seatOnly
    control.stopping = true
    try {
      const {response, result} = await postJSON('/escape', {mode: action.mode, version: action.version}, 6500)
      if (limited && result.acknowledged) live.lock()
      if (!response.ok || !result.acknowledged) showNotice(result.error || '退出动作未确认，请核对实际姿态。')
    } catch {
      showNotice('退出动作未确认，请核对实际姿态。')
    } finally {
      control.stopping = false
      refreshState()
    }
  }

  async function stopImmediately() {
    if (control.stopping || (live && !live.connected)) return
    control.stopping = true
    // Retire the page's jog token as well, including a start still in flight.
    cancelInput()
    try {
      const { response, result } = await request('/api/command/stop', { method: 'POST', keepalive: true }, 2000)
      if (live && response.ok && result.stop_pending) {
        live.trackStop()
        return 'pending'
      }
      if (response.ok && result.acknowledged) return 'acknowledged'
      showNotice(result.error || '停止指令未确认，请检查机械狗。')
    } catch {
      showNotice('停止指令未确认，请检查机械狗。')
    } finally {
      control.stopping = false
      if (!document.hidden) refreshState()
    }
  }

  useEventListener(window, 'keydown', event => {
    if (!focused() || (live && !area.value)) return
    const target = keyTarget(event)
    if (live && target.closest?.('#live') && event.code !== 'Escape') return
    if (event.code === 'Escape' || event.key === 'Escape') {
      event.preventDefault()
      if (event.repeat) return
      if (shortcuts?.editing) return shortcuts.cancel()
      if (live && escapeAction().kind === 'exit' && (event.isComposing || event.ctrlKey || event.altKey ||
        event.metaKey || event.shiftKey || target.closest?.('input,select,textarea,[contenteditable="true"]'))) return
      if (capture.value) stopWalking()
      else handleEscape()
      return
    }
    if (control.vr && event.code !== 'Space') return
    if (capture.value && event.code !== 'Space') {
      const command = keyButton(event.code)?.command
      if (event.shiftKey || !(jogCommands.has(command) || modeCommands.has(command))) return
    }
    if (shortcuts?.editing) return
    if (typing(event)) return
    if (event.code === 'Space' && (live || control.input)) {
      event.preventDefault()
      if (!live) return cancelInput()
      if (!event.repeat && live.connected) stopWalking()
      return
    }
    if (event.code === 'Enter' || (event.code === 'Space' && target.closest?.('button'))) return
    if (event.shiftKey && event.code !== 'Space') {
      if (shortcuts?.has(event.code)) {
        event.preventDefault()
        if (!event.repeat) shortcuts.press(event.code)
      }
      return
    }
    if (live && event.code === 'KeyV') {
      event.preventDefault()
      if (!event.repeat) changeMode(!control.poseMode)
      return
    }
    const button = keyButton(control.poseMode ? poseKeys.get(event.code) ?? event.code : event.code)
    if (!button) return
    if (button.key && !button.disabled) return input.keyDown(button,event)
    event.preventDefault()
    if (event.repeat) return
    if (button.disabled) {
      if (!control.poseMode && live?.canDrive && jogCommands.has(button.command)
          && [13, 14, 15].includes(control.result.state?.fsm_id) && !control.result.state.process_state)
        showNotice('当前正在调节机身，请先按 R 恢复平衡站立，再按方向键。')
      return
    }
    if (live && attitudeCommands.has(button.command)) pressDirection(button, event.code)
    else executeCommand(button)
  })
  useEventListener(window, 'keyup', input.keyUp)
  function focusout(event) {
    if (shortcuts?.editing || event.currentTarget.contains(event.relatedTarget)) return
    if (control.input?.pose && focused()) {
      if (!control.input.reset) centerAttitude()
      return
    }
    cancelInput()
  }
  useEventListener(window, 'workspace:settings-open', cancelInput)
  useEventListener(window, 'blur', cancelInput)
  useEventListener(window, 'pagehide', cancelInput)
  useEventListener(document, 'visibilitychange', () => {
    if (document.hidden) cancelInput()
    else if (!live) refreshState()
  })
  if (live) {
    watch(() => live.connected, connected => {
      if (!connected) {
        resetDriveSpeed()
        control.poseMode = false
      }
    }, {flush:'sync'})
    live.start({request, applyResult, cancelInput, resetDriveSpeed, showNotice, focus})
  } else onMounted(refreshState)
  onBeforeUnmount(() => {
    disposed = true
    cancelInput()
    clearTimeout(noticeTimer)
  })
  return {
    vrActions:{
      ready:()=>Boolean(control.vr && live.canDrive && !capture.value && focused() &&
        !document.querySelector('dialog[open]') && !control.poseMode && !control.stopping),
      move:moveVR,
      canRecover:()=>!byCommand.get('recovery-stand').blocked,
      action:command=>executeCommand(byCommand.get(command),true),
      brake:()=>{ if (control.vr && live.enabled) return stopImmediately() },
    },
    control, area, keyRows, keyButton, cap, slot, label, changeMode, pickPose, shortcuts, sticks, posture,
    escape, escapeSdk, layoutLocked, speedLocked, modeLocked, resetOnExit, walking,
    refreshState, handleEscape, ...input, focusout, device, executeCommand, ...settings,
    setSpeeds:next=>!speedLocked.value && settings.setSpeeds(next),
  }
}
