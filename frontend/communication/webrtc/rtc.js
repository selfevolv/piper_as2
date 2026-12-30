import {computed, onScopeDispose, shallowRef, triggerRef} from 'vue'
import {defineStore} from 'pinia'
import {tabVideo} from './tabVideo'

// ICE and the media tracks belong to the tab. The control lease belongs to Drive.
export const useRtc = defineStore('rtc', () => session('/rtc'))
export const useDiagnosticRtc = defineStore('diagnosticRtc', () => session('/diagnostics/rtc'))

// Match WebRTCDataChannel.deal_array_buffer. Only inspect the header here.
// Keep the complete original packet for the SDK, including any LiDAR prefix.
const headerDecoder = new TextDecoder()
function binaryHeader(buffer) {
  const view = new DataView(buffer)
  const lidar = view.getUint32(0, true) === 2
  const offset = lidar ? 12 : 4
  const length = lidar ? view.getUint32(4, true) : view.getUint16(0, true)
  return JSON.parse(headerDecoder.decode(new Uint8Array(buffer, offset, length)))
}

function session(endpoint) {
  const current = shallowRef(null)
  const videoStream = shallowRef(null)
  const viewers = new Set()
  function connect(options = {}, onDevices) {
    if (current.value) return Promise.reject(Error('请先断开当前连接'))
    return new Promise((resolve, reject) => {
      const pc = new RTCPeerConnection({iceServers: [], bundlePolicy: 'max-bundle'})
      const channel = pc.createDataChannel('data')
      channel.binaryType = 'arraybuffer'
      const audio = pc.addTransceiver('audio', {direction:'sendrecv'})
      pc.addTransceiver('video', {direction: 'recvonly'})
      const ws = new WebSocket(new URL(endpoint, location.href).href.replace(/^http/, 'ws'))
      const stream = new MediaStream()
      const listeners = new Map(), sdk = new Set()
      const remote = options.mode === 'STA-T'
      let timer, finishGathering
      function timeout(ms, stage="连接") {
        clearTimeout(timer)
        timer = setTimeout(() => close(stage+'超时，请重试'), ms)
      }
      timeout(remote ? 35000 : 30000,remote?'登录宇树账号':'连接')
      let heartbeat, last, ready = false, context, output, next = 0, warm = 0
      const playing = new Set()
      function stopAudio() {
        for (const node of playing) node.stop()
        playing.clear()
        next = warm
      }
      async function play(buffer) {
        if (!['sendrecv','sendonly'].includes(audio.currentDirection)) throw Error('设备未接受音频')
        if (!context) {
          context = new AudioContext()
          output = context.createMediaStreamDestination()
          await audio.sender.replaceTrack(output.stream.getAudioTracks()[0])
          next = warm = context.currentTime + 9
        }
        await context.resume()
        if (current.value?.close !== close) throw Error("连接已断开")
        const start = Math.max(next, context.currentTime)
        if (start + buffer.duration - Math.max(warm,context.currentTime) > 30) throw Error('音频队列已满')
        const node = context.createBufferSource()
        node.buffer = buffer
        node.connect(output)
        node.onended = () => playing.delete(node)
        playing.add(node)
        node.start(start)
        next = start + buffer.duration
      }
      let joints
      current.value = {get joints() { return joints }, close, play, stopAudio, stream, listeners, sdk, send, get ready() { return ready }}
      function close(reason) {
        if (current.value?.close !== close) return
        const video = current.value.video
        current.value = null
        viewers.clear()
        video?.close()
        videoStream.value = null
        clearTimeout(timer)
        clearInterval(heartbeat)
        stopAudio()
        if (output) for (const track of output.stream.getTracks()) track.stop()
        context?.close()
        for (const track of stream.getTracks()) track.stop()
        listeners.clear()
        finishGathering?.()
        pc.close()
        ws.close()
        reject(Error(reason || '连接已断开'))
      }
      const fail = e => close(e.message || '浏览器通信中断')
      const post = data => ws.send(JSON.stringify(data))
      function send(frame) {
        if (frame.topic === 'rt/uslam/client_command' && typeof frame.data === 'string' && frame.data.startsWith('as2kcp/')) {
          // Leave capacity for the control RPCs. KCP recovers unacknowledged packets.
          if (channel.bufferedAmount + frame.data.length > 65536) return
        }
        if (channel.readyState !== 'open' || channel.bufferedAmount > 131072) return close('数据通道拥塞')
        channel.send(JSON.stringify(frame))
      }
      async function beat() {
        if (performance.now() - last > 7000) return close('设备心跳超时')
        const now = new Date()
        send({type:'heartbeat', topic:'', data:{timeInNum:Math.floor(+now/1000),
          timeInStr:now.toISOString().slice(0,19).replace('T',' ')}})
        const stats = await pc.getStats()
        const transport = [...stats.values()].find(s => s.type === 'transport' && s.selectedCandidatePairId)
        const pair = stats.get(transport?.selectedCandidatePairId)
        const local = stats.get(pair?.localCandidateId)
        const source = local?.protocol === 'udp' && (/^[0-9.]+$/.test(local.address) ? local.address : local.port)
        post({source:source || '', remote:stats.get(pair?.remoteCandidateId)?.address, time:Date.now()})
      }
      pc.ontrack = ({track}) => {
        if (current.value?.close !== close || track.kind !== 'video') return
        stream.addTrack(track)
        triggerRef(current)
      }
      pc.oniceconnectionstatechange = () => {
        if (pc.iceConnectionState === 'failed') close('ICE 连接失败，请核对所选网卡和设备地址')
      }
      ws.onerror = ws.onclose = channel.onerror = channel.onclose = fail
      async function sendOffer(fields) {
        await pc.setLocalDescription(await pc.createOffer())
        if (pc.iceGatheringState !== 'complete') await new Promise(done => {
          // An idle virtual adapter must not hold a usable LAN offer open.
          let fallback
          finishGathering = () => {
            clearTimeout(fallback)
            pc.onicegatheringstatechange = pc.onicecandidate = null
            finishGathering = null
            done()
          }
          pc.onicegatheringstatechange = () => {
            if (pc.iceGatheringState === 'complete') finishGathering?.()
          }
          if (!remote) {
            const check = () => {
              const candidates = pc.localDescription?.sdp.split('\n') || []
              const usable = candidates.some(line => {
                const parts = line.trim().split(/\s+/)
                return line.startsWith('a=candidate:') && parts[2]?.toLowerCase()==='udp' &&
                  parts[1]==='1' && parts[4]===fields.source
              })
              if (usable && !fallback) fallback=setTimeout(finishGathering, 500)
            }
            pc.onicecandidate=check
            check()
          }
        })
        if (current.value?.close === close) {
          if(remote)timeout(22000,'WebRTC 交换会话描述')
          post({...fields, sdp:pc.localDescription.sdp})
        }
      }
      ws.onopen = async () => {
        try {
          if (!remote) return await sendOffer(options)
          post(options)
          options.password = ''
        } catch (e) { fail(e) }
      }
      ws.onmessage = async event => {
        try {
          if (current.value?.close !== close) return
          const m = JSON.parse(event.data)
          if (m.error) return close(m.error)
          if (remote && m.stage==='devices')return timeout(32000,'获取设备列表')
          if (remote && m.devices) {
            timeout(120000,'选择设备')
            onDevices(m.devices, serial => {
              if (current.value?.close !== close) return
              timeout(27000,'获取中继服务')
              post({serial})
            })
            return
          }
          if (remote && m.iceServer) {
            timeout(22000,"WebRTC 收集 ICE 候选")
            pc.setConfiguration({iceServers:[m.iceServer], bundlePolicy:'max-bundle'})
            return await sendOffer({})
          }
          if (m.answer) {
            timeout(remote ? 17000 : 12000,'WebRTC 数据通道验证')
            return await pc.setRemoteDescription(m.answer)
          }
          if (m.response) {
            if (remote) timeout(17000, 'WebRTC 数据通道验证')
            return send({type:'validation', topic:'', data:m.response})
          }
          if (m.connected) {
            if (ready) return
            current.value.tab = m.tab
            current.value.video = tabVideo(m.group, stream, enabled => {
              if (channel.readyState === 'open') send({type:'vid',topic:'',data:enabled?'on':'off'})
            }, value => {videoStream.value = value})
            ready = true
            triggerRef(current)
            last = performance.now()
            clearTimeout(timer)
            heartbeat = setInterval(() => beat().catch(fail), 2000)
            await beat()
            return resolve(m)
          }
          if (!ready || Math.abs(Date.now() - m.time) > 150) return close('指令已过期')
          for (const frame of m.frames) {
            if (frame.type === 'subscribe') {
              sdk.add(frame.topic)
              if (listeners.has(frame.topic)) continue
            }
            if (frame.type === 'unsubscribe') {
              sdk.delete(frame.topic)
              if (frame.topic==='rt/lf/lowstate') joints=null
              if (listeners.has(frame.topic)) continue
            }
            send(frame)
          }
        } catch (e) { fail(e) }
      }
      channel.onmessage = event => {
        try {
          const binary = typeof event.data !== 'string'
          const frame = binary ? binaryHeader(event.data) : JSON.parse(event.data)
          const {type, topic, data} = frame
          if (ws.bufferedAmount > 262144 && topic === 'rt/uslam/server_log' &&
              (typeof data === 'string' ? data : data?.data)?.startsWith?.('AS2KCP ')) return
          if (ws.bufferedAmount > 524288) return close('本机通信拥塞')
          if (type === 'validation') return post(data === 'Validation Ok.' ? {validated:true} : {challenge:data})
          if (type === 'heartbeat') { last = performance.now(); return }
          if (!ready) return
          if (type === 'msg') {
            listeners.get(topic)?.forEach(callback => callback(frame))
            if (!sdk.has(topic)) return
            // Passive copy only. A preview must never keep the optional
            // low-rate subscription alive when the SDK sheds traffic.
            if (topic==='rt/lf/lowstate') {
              const motors=data?.motor_state
              joints=Array.isArray(motors) ?
                {time:performance.now(),q:motors.slice(0,12).map(m=>m?.q)} : null
            }
          }
          if (binary) {
            const stamp = new DataView(new ArrayBuffer(8))
            stamp.setBigUint64(0, BigInt(Date.now()), true)
            return ws.send(new Blob([stamp, event.data]))
          }
          // Forward the original JSON without re-encoding large telemetry messages.
          ws.send(`{"frames":[${event.data}],"time":${Date.now()}}`)
        } catch (e) { fail(e) }
      }
    })
  }
  const close = () => current.value?.close()
  window.addEventListener('pagehide', close)
  onScopeDispose(() => {
    window.removeEventListener('pagehide', close)
    close()
  })
  return {
    connect, close,
    jointFrame: () => current.value?.joints,
    tab: computed(() => current.value?.tab),
    play: buffer => current.value.play(buffer),
    stopAudio: () => current.value?.stopAudio(),
    connected: computed(() => Boolean(current.value?.ready)),
    stream: computed(() => current.value?.stream || null),
    videoStream,
    // The camera pane and the paired headset share a single upstream subscription.
    video(enabled, owner='pane') {
      if (!current.value?.video) return
      const active = viewers.size > 0
      if (enabled) viewers.add(owner)
      else viewers.delete(owner)
      if (active !== (viewers.size > 0)) current.value.video.watch(!active)
    },
    subscribe(topic, callback) {
      const {listeners, sdk, send} = current.value
      if (!listeners.has(topic)) {
        listeners.set(topic, new Set())
        if (!sdk.has(topic)) send({type:'subscribe', topic})
      }
      const callbacks = listeners.get(topic)
      callbacks.add(callback)
      return () => {
        if (current.value?.listeners !== listeners || !callbacks.delete(callback) || callbacks.size) return
        listeners.delete(topic)
        if (!sdk.has(topic)) send({type:'unsubscribe', topic})
      }
    }
  }
}
