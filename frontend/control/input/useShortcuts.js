import {computed, shallowReactive, watchSyncEffect, ref, nextTick, onBeforeUnmount} from 'vue'
import {useRtc} from '../../communication/webrtc/rtc'

export function useShortcuts({live, request, showNotice, postureNames, control, bindings}) {
  const rtc = useRtc()
  const dialog = ref(null), file = ref(null), resultText = ref(''), errorText = ref(''), applying = ref(false)
  const groups = [
    ['1234567890', '步态', '特殊步态、跳跃与控制设置'],
    ['QWERTYUIO', '互动', '互动动作与状态'],
    ['ASDFGHJ', '音频灯光', '音频、音量与头灯'],
    ['KLZXCVBN', '语音', '唤醒词与语音指令'],
  ]
  const modeNames = ['', '唤醒词', '按键说话', '关闭']
  const instructions = {
    stance: '切换支撑姿态可能失去平衡。请确认已停稳，地面平整、周围无人、电量充足且无外加载荷。再次使用同一组合键可退出。',
    jump: '机器狗会腾空。请确认已经停稳，起落区域和上方空间充足，地面防滑且无人靠近。',
    flip: '当前 WebRTC 固件可能不支持空翻。请先确认机型与固件支持，场地满足厂家要求，机器狗未负载且周围无人。',
    gesture: '请确认机器狗已停稳，周围留有动作空间。停止移动键无法保证中断此动作。',
    SetAutoRecovery: '开启后机器狗跌倒时可能自行翻滚起身。有外加载荷时请勿开启。',
    SwitchJoystick: '关闭会屏蔽物理及虚拟摇杆输入。开启前请确认摇杆回中，无人操作遥控器。',
    SetOfflineVoiceEnable: '开启后可能响应附近的语音指令。请确认现场安全，设置会保留到下次开机。',
  }
  const operation = shallowReactive({pending:'', draft:null})
  const byCode = new Map()
  const rows = groups.map(([letters, tab, title]) => {
    const methods = Object.keys(bindings).filter(method => letters.includes(bindings[method][0]))
    for (const method of methods) {
      const key = bindings[method][0]
      byCode.set((/\d/.test(key) ? 'Digit' : 'Key') + key, method)
    }
    return {title, tab, methods}
  })
  const modeId = computed(() => control.result.state?.fsm_id)
  const blocked = computed(() => Boolean(control.input || control.busy || control.stopping || live.stopping || operation.pending))
  function shortcut(method) {
    const [key, name, kind, mode] = bindings[method]
    const unsupported = live.unsupportedKeys.includes(method)
    const busy = operation.pending === method || live.runningKey === method
    const disabled = !live.enabled || unsupported || !live.shortcuts.includes(method) ||
      (method !== 'PlayStop' && blocked.value) || busy
    const label = kind === 'stance' && modeId.value === mode ? '退出' + name : name
    return {method, key, kind, label, unsupported, busy, disabled}
  }
  const choices = computed(() => rows.map(row => ({title:row.title, tab:row.tab, methods:row.methods.map(shortcut)})))
  watchSyncEffect(() => {
    const {draft} = operation
    if (draft && (shortcut(draft.method).disabled || draft.mode !== modeId.value)) cancel()
  })

  function cancel() {
    operation.draft = null
    dialog.value?.close()
  }

  function choose(method) {
    const {disabled, label, key, kind} = shortcut(method)
    if (operation.draft || disabled || document.hidden || !document.hasFocus()) return
    if (kind === 'read' || kind === 'stop') return send(method, {})
    if (kind === 'pcm' && !file.value.files[0]) {
      file.value.closest('details').open = true
      file.value.focus()
      showNotice('请先在组合键下方选择本机音频。')
      return
    }
    errorText.value = ''
    operation.draft = {
      method, key, label, kind, mode:modeId.value,
      description:kind === 'pcm' ? file.value.files[0].name : instructions[method] || instructions[kind],
      moving:['stance', 'jump', 'flip', 'gesture'].includes(kind),
      args:kind === 'stance' ? {enter:modeId.value !== bindings[method][3]} : {},
    }
    nextTick(() => { if (operation.draft) dialog.value?.showModal() })
  }

  // Decode locally. Only the sample count goes to the control lease check.
  async function pcm(file) {
    if (!file || file.size > 16 * 1024 * 1024) throw Error('请选择不超过 16 MB 的音频文件。')
    const decoder = new OfflineAudioContext(1, 1, 16000)
    const decoded = await decoder.decodeAudioData(await file.arrayBuffer())
    if (!decoded.length || decoded.length > 480000) throw Error('音频不能超过 30 秒。')
    return decoded
  }

  async function submit(event) {
    const selected = operation.draft
    if (!selected || applying.value) return
    const {method, args} = selected
    applying.value = true
    try {
      for (const [key, value] of new FormData(event.currentTarget)) {
        if (key === 'safe') continue
        args[key] = ['r', 'g', 'b', 'volume', 'mode', 'enabled', 'speaker'].includes(key) ? Number(value) : value.trim()
      }
      if (method === 'SetWakeupName' && !args.cn && !args.en) throw Error('请至少填写一个唤醒词。')
      const payload = method === 'PlayStream' ? await pcm(file.value.files[0]) : args
      if (selected !== operation.draft || !document.hasFocus() || shortcut(method).disabled) return
      cancel()
      send(method, payload)
    } catch (error) {
      if (operation.draft === selected) errorText.value = error.message || '无法读取音频'
    } finally {
      applying.value = false
    }
  }
  function describe(method, value) {
    if (method === 'PlayStream') return '已加入播放队列'
    if (method === 'TtsMaker') return '已加入朗读队列'
    if (bindings[method][2] !== 'read') return '已收到回执'
    if (value == null) return '设备未返回数据'
    if (method === 'GetVolume') return value.volume == null ? '未知' : value.volume + '%'
    if (method === 'GetVuiMode') return modeNames[value] || '未知'
    if (method === 'GetWakeupName') return [value.cn_name, value.en_name].filter(Boolean).join(' / ') || '未设置'
    if (method === 'GetState') {
      return [postureNames[value.fsm_id] || value.fsm_name || '姿态未知',
        ['低速档', '高速档'][value.speed_level], ['自动起身关', '自动起身开'][value.auto_recovery_switch],
        ['空闲', '动作进行中'][value.process_state]].filter(Boolean).join(' · ')
    }
    return ['已关闭', '已开启'][value] || '未知'
  }

  let audioEpoch = 0
  async function send(method, data) {
    const label = shortcut(method).label
    const stream = method === 'PlayStream'
    const session = stream && rtc.stream
    const headers = {'X-AS2-Confirm': method, 'Content-Type': 'application/json'}
    if (method === 'PlayStop') {
      audioEpoch++
      rtc.stopAudio()
    }
    const epoch = audioEpoch
    if (method !== 'PlayStop') operation.pending = method
    resultText.value = label + ' · 等待回执'
    try {
      const {response, result} = await request('/api/shortcut/' + method, {
        method: 'POST', headers, body: JSON.stringify(stream ? {samples:data.length} : data),
      }, 55000)
      if (stream && response.ok) {
        if (!result.authorized || epoch !== audioEpoch || session !== rtc.stream || !document.hasFocus()) return
        await rtc.play(data)
      }
      resultText.value = label + ' · ' + (response.ok ? describe(method, result.value) : result.error)
    } catch {
      resultText.value = label + ' · 未收到回执，请核对设备状态'
    } finally {
      if (operation.pending === method) operation.pending = ''
      showNotice(resultText.value)
      await live.poll()
    }
  }

  onBeforeUnmount(() => { audioEpoch++ })
  return {
    choices, operation, dialog, file, resultText, errorText, applying, choose, submit, cancel,
    get editing() { return Boolean(operation.draft) },
    get pending() { return Boolean(operation.pending) },
    has: code => byCode.has(code),
    press: code => choose(byCode.get(code)),
  }
}
