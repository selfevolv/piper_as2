const preview = document.body.classList.contains('preview')
const connection = document.querySelector('#connection')
const posture = document.querySelector('#posture')
const postureHint = document.querySelector('#posture-hint')
const refresh = document.querySelector('#refresh')
const emergencyStop = document.querySelector('#emergency-stop')
const notice = document.querySelector('#notice')
const controlArea = document.querySelector('#device-controls')
const keyboardMain = document.querySelector('#keyboard-main')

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
  Space: '空格', Comma: ',', Period: '.', Slash: '/',
}
const keyActions = {
  Escape: ['emergency-stop', '即停', 'gripper', 'StopMove()'],
  Digit1: ['stand-up', '站起', 'workflow', 'StandUp()'],
  Digit2: ['stand-down', '蹲下', 'workflow', 'StandDown()'],
  Digit3: ['balance-stand', '平衡站立', 'workflow', 'BalanceStand()'],
  Digit4: ['recovery-stand', '恢复站立', 'workflow', 'RecoveryStand()'],
  Digit5: ['damp', '阻尼', 'gripper', 'Damp()'],
  Digit6: ['gait-walk', '普通步态', 'workflow', 'SwitchGait()'],
  Digit7: ['gait-run', '跑步步态', 'workflow', 'SwitchGait()'],
  Digit8: ['gait-climb', '攀爬步态', 'workflow', 'SwitchGait()'],
  Digit9: ['speed-low', '低速档', 'workflow', 'SpeedLevel()'],
  Digit0: ['speed-high', '高速档', 'workflow', 'SpeedLevel()'],
  KeyW: ['forward', '前进', 'translation', 'Move()'],
  KeyS: ['back', '后退', 'translation', 'Move()'],
  KeyA: ['left', '左移', 'translation', 'Move()'],
  KeyD: ['right', '右移', 'translation', 'Move()'],
  KeyZ: ['turn-left', '左转', 'translation', 'Move()'],
  KeyC: ['turn-right', '右转', 'translation', 'Move()'],
  KeyQ: ['raise-body', '升高机身', 'rotation', 'BodyHeight()'],
  KeyE: ['lower-body', '降低机身', 'rotation', 'BodyHeight()'],
  KeyR: ['body-reset', '机身复位', 'rotation', 'BalanceStand()'],
  KeyT: ['body-forward', '机身前移', 'rotation', 'BodyPosition()'],
  KeyG: ['body-back', '机身后移', 'rotation', 'BodyPosition()'],
  KeyF: ['body-left', '机身左移', 'rotation', 'BodyPosition()'],
  KeyH: ['body-right', '机身右移', 'rotation', 'BodyPosition()'],
  KeyI: ['roll-left', '左横滚', 'rotation', 'Euler()'],
  KeyK: ['roll-right', '右横滚', 'rotation', 'Euler()'],
  KeyJ: ['pitch-up', '抬头', 'rotation', 'Euler()'],
  KeyL: ['pitch-down', '低头', 'rotation', 'Euler()'],
  KeyU: ['yaw-left', '机身左摆', 'rotation', 'Euler()'],
  KeyO: ['yaw-right', '机身右摆', 'rotation', 'Euler()'],
  Space: ['stop', '停止移动', 'gripper', 'StopMove()'],
}
const jogCommands = new Set(['forward', 'back', 'left', 'right', 'turn-left', 'turn-right'])
const postureNames = {
  0: '阻尼', 1: '蹲下', 2: '站立', 3: '普通步态', 4: '跑步步态', 5: '攀爬步态',
  13: '机身高度控制',
}
const keyButtons = new Map()

// Match the reference keyboard's row order, key width, and keycap structure.
for (const row of keyRows) {
  const rowElement = document.createElement('div')
  rowElement.className = row.includes('Space') ? 'keyboard-row space-row' : 'keyboard-row'
  for (const code of row) {
    const slot = document.createElement('div')
    slot.className = 'keyboard-slot'
    slot.dataset.code = code
    const action = keyActions[code]
    const key = document.createElement(action ? 'button' : 'span')
    const label = keyNames[code] || code.replace(/^(Key|Digit)/, '')
    key.className = 'keyboard-key'
    key.dataset.code = code
    const keycap = document.createElement('kbd')
    keycap.textContent = label
    key.append(keycap)
    if (action) {
      const [command, name, group, sdk] = action
      key.type = 'button'
      key.disabled = true
      key.classList.add(group)
      key.dataset.command = command
      key.setAttribute('aria-label', `${label}：${name}`)
      key.setAttribute('aria-pressed', 'false')
      key.title = sdk
      const hint = document.createElement('small')
      hint.textContent = name
      key.append(hint)
      keyButtons.set(code, key)
    } else {
      key.setAttribute('aria-hidden', 'true')
    }
    slot.append(key)
    rowElement.append(slot)
  }
  keyboardMain.append(rowElement)
}

const buttons = Array.from(controlArea.querySelectorAll('button[data-command]'))
const HOLD_DELAY_MS = 160
const RENEW_INTERVAL_MS = 120
const TAP_SETTLE_MS = 330
let state = null
let allowed = new Set()
let busy = ''
let stoppingImmediately = false
let motion = null
let pointer = null
let noticeTimer
let tokenCounter = 0

function render() {
  if (preview) {
    connection.textContent = '演示模式 · 控制已禁用'
    refresh.disabled = emergencyStop.disabled = true
    for (const button of buttons) button.disabled = true
    return
  }
  connection.textContent = state ? '已连接' : busy ? '查询中' : '未连接'
  connection.dataset.state = state ? 'online' : busy ? '' : 'offline'
  posture.textContent = state
    ? (state.process_state !== 0 ? '动作进行中' : postureNames[state.fsm_id] || state.fsm_name)
    : '—'
  postureHint.hidden = !(Number(state?.fsm_id) === 2 && allowed.has('balance-stand'))
  refresh.disabled = Boolean(busy || motion || stoppingImmediately)
  emergencyStop.setAttribute('aria-busy', String(stoppingImmediately))
  for (const button of buttons) {
    const command = button.dataset.command
    const isActive = Boolean(motion && !motion.stopping && button === motion.button)
    button.disabled = command !== 'emergency-stop'
      && (stoppingImmediately || (motion ? command !== 'stop' && !isActive : Boolean(busy)))
    button.classList.toggle('pressed', isActive)
    if (button.classList.contains('keyboard-key')) button.setAttribute('aria-pressed', String(isActive))
  }
}

function showNotice(message) {
  clearTimeout(noticeTimer)
  notice.textContent = message
  noticeTimer = setTimeout(() => { notice.textContent = '' }, 7000)
}

async function request(path, options, timeout = 12000) {
  const controller = new AbortController()
  const timer = setTimeout(() => controller.abort(), timeout)
  try {
    const response = await fetch(path, { cache: 'no-store', signal: controller.signal, ...options })
    return { response, result: await response.json() }
  } finally {
    clearTimeout(timer)
  }
}

function applyResult(result) {
  state = result.state || null
  allowed = new Set(result.allowed || [])
}

async function refreshState() {
  if (preview) return render()
  if (busy || motion || stoppingImmediately) return
  busy = 'status'
  render()
  try {
    const { response, result } = await request('/api/status')
    applyResult(result)
    if (!response.ok) showNotice(result.error || '无法读取机械狗状态。')
  } catch {
    applyResult({})
    showNotice('无法读取机械狗状态。')
  } finally {
    busy = ''
    render()
  }
}

async function executeCommand(button) {
  const command = button.dataset.command
  if (command === 'emergency-stop') return stopImmediately()
  if (command === 'stop') {
    if (pointer || motion) cancelInput()
    if (motion) return
  }
  if (busy || motion || button.disabled) return
  busy = command
  render()
  button.classList.add('pressed')
  if (button.classList.contains('keyboard-key')) button.setAttribute('aria-pressed', 'true')
  try {
    const { response, result } = await request('/api/command/' + command, { method: 'POST' })
    applyResult(result)
    if (!response.ok) showNotice(result.error || '指令未完成。')
    else if (result.confirmed) showNotice('已回读确认动作结果。')
    else if (result.acknowledged) showNotice('SDK 已接受指令。')
  } catch {
    applyResult({})
    showNotice('未能确认指令结果，请刷新状态。')
  } finally {
    button.classList.remove('pressed')
    if (button.classList.contains('keyboard-key')) button.setAttribute('aria-pressed', 'false')
    busy = ''
    render()
  }
}

function jogRequest(active, phase) {
  return request('/api/jog/' + active.command, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ phase, token: active.token }),
    keepalive: phase === 'stop',
  }, 2000)
}

function finishMotion(active) {
  clearTimeout(active.timer)
  if (motion !== active) return
  motion = null
  render()
  if (!document.hidden) refreshState()
}

function stopMotion(active) {
  if (!active || active.stopping) return
  active.stopping = true
  clearTimeout(active.timer)
  render()
  jogRequest(active, 'stop').then(({ response, result }) => {
    if (!response.ok) showNotice(result.error || '停止指令未确认，请检查机械狗。')
  }).catch(() => {
    showNotice('停止指令未确认，请检查机械狗。')
  }).finally(() => finishMotion(active))
}

async function sendJog(active, phase) {
  const started = performance.now()
  try {
    const { response, result } = await jogRequest(active, phase)
    if (active.stopping || motion !== active) return
    if (!response.ok) {
      showNotice(result.error || '移动指令未确认。')
      stopMotion(active)
      return
    }
    const elapsed = performance.now() - started
    active.timer = phase === 'tap'
      ? setTimeout(() => finishMotion(active), TAP_SETTLE_MS)
      : setTimeout(() => sendJog(active, 'renew'), Math.max(0, RENEW_INTERVAL_MS - elapsed))
  } catch {
    if (active.stopping || motion !== active) return
    showNotice('移动指令未确认，请刷新状态。')
    stopMotion(active)
  }
}

function beginMotion(button, phase, source) {
  if (button.disabled || busy || motion || document.hidden || !document.hasFocus()) return
  motion = {
    button, source, command: button.dataset.command,
    token: `${Date.now().toString(36)}-${++tokenCounter}-${Math.random().toString(36).slice(2)}`,
    stopping: false,
  }
  render()
  sendJog(motion, phase)
}

function cancelInput() {
  if (pointer) {
    clearTimeout(pointer.timer)
    pointer.cancelled = true
  }
  stopMotion(motion)
}

async function stopImmediately() {
  if (stoppingImmediately) return
  stoppingImmediately = true
  // Retire the page's jog token as well, including a start still in flight.
  cancelInput()
  render()
  try {
    const { response, result } = await request('/api/command/stop', { method: 'POST', keepalive: true }, 2000)
    if (!response.ok || !result.acknowledged) {
      showNotice(result.error || '停止指令未确认，请检查机械狗。')
    } else {
      showNotice('SDK 已接受停止移动指令。')
    }
  } catch {
    showNotice('停止指令未确认，请检查机械狗。')
  } finally {
    stoppingImmediately = false
    render()
    if (!document.hidden) refreshState()
  }
}

for (const button of buttons) {
  if (!jogCommands.has(button.dataset.command)) {
    button.addEventListener('click', () => executeCommand(button))
    continue
  }
  button.addEventListener('pointerdown', event => {
    if (event.button !== 0 || !event.isPrimary || button.disabled || busy || motion) return
    const pending = { button, id: event.pointerId, held: false, cancelled: false }
    pointer = pending
    button.focus({ preventScroll: true })
    button.setPointerCapture(event.pointerId)
    pending.timer = setTimeout(() => {
      if (pointer !== pending || pending.cancelled) return
      pending.held = true
      beginMotion(button, 'start', event.pointerId)
    }, HOLD_DELAY_MS)
  })
  button.addEventListener('pointerup', event => {
    if (pointer?.button !== button || pointer.id !== event.pointerId) return
    clearTimeout(pointer.timer)
    if (motion?.source === event.pointerId) stopMotion(motion)
    pointer.released = true
  })
  function cancelPointer(event) {
    if (pointer?.button === button && pointer.id === event.pointerId && !pointer.released) cancelInput()
  }
  button.addEventListener('pointercancel', cancelPointer)
  button.addEventListener('lostpointercapture', cancelPointer)
  button.addEventListener('contextmenu', event => event.preventDefault())
  button.addEventListener('click', event => {
    if (event.detail && pointer?.button === button) {
      const { held, cancelled } = pointer
      pointer = null
      if (held || cancelled) return
    }
    beginMotion(button, 'tap', null)
  })
}

window.addEventListener('keydown', event => {
  if (preview || document.hidden || !document.hasFocus()) return
  if (event.code === 'Escape' || event.key === 'Escape') {
    event.preventDefault()
    if (!event.repeat) stopImmediately()
    return
  }
  if (event.defaultPrevented || event.isComposing || event.ctrlKey || event.metaKey || event.altKey
      || event.target.closest?.('input, select, textarea, [contenteditable]:not([contenteditable="false"])')) return
  if (motion && event.code === 'Space') {
    event.preventDefault()
    cancelInput()
    return
  }
  if (event.code === 'Enter' || (event.code === 'Space' && event.target.closest?.('button'))) return
  const button = keyButtons.get(event.code)
  if (!button) return
  event.preventDefault()
  if (event.repeat || button.disabled) return
  if (jogCommands.has(button.dataset.command)) beginMotion(button, 'start', event.code)
  else executeCommand(button)
})
window.addEventListener('keyup', event => {
  if (motion?.source === event.code) stopMotion(motion)
})
controlArea.addEventListener('focusout', event => {
  if (!controlArea.contains(event.relatedTarget)) cancelInput()
})
window.addEventListener('blur', cancelInput)
window.addEventListener('pagehide', cancelInput)
document.addEventListener('visibilitychange', () => {
  if (document.hidden) cancelInput()
  else refreshState()
})
refresh.addEventListener('click', refreshState)
emergencyStop.addEventListener('click', stopImmediately)
refreshState()
