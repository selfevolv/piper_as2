'use strict'

import {CLOUD} from '../cloud.js'

// The driving tab owns the robot session. The preview channel has no input authority.
export const createVrControl = ({onChange,canInteract,onCloud=()=>{}}) => {
  const video = document.createElement('video')
  video.autoplay = video.muted = video.playsInline = true
  let pc, channel, interruptedAt, report, last = 0, pending = false, enabled = false, sent = 0
  let stop, brake, brakeId = 0, brakeReady = false, triggerUp = false, faceAction = 0
  let frameTime = -Infinity, frameRequest, track
  const videoReady = () => track?.readyState==='live' && !track.muted && !video.paused &&
    video.readyState>=2 && performance.now()-frameTime<300
  function clearVideo() {
    if (frameRequest != null) video.cancelVideoFrameCallback?.(frameRequest)
    frameRequest = track = undefined
    frameTime = -Infinity
    video.srcObject = null
  }
  function retryBrake() {
    if (brake?.status!=='sent' || stop?.readyState!=='open' || !fresh() || stop.bufferedAmount) return
    stop.send(JSON.stringify({id:brake.id,echo:report.time,layout}))
  }
  function brakeLabel() {
    if (brake.status==='acknowledged') {
      if (!authorized()) return '设备已响应制动 · 等待电脑授权'
      if (!videoReady()) return '设备已响应制动 · 等待新画面'
      if (brake.confirm==='pressed') return '松开左侧握键 · 保持回中'
      if (brake.confirm==='ready') return '确认停稳后按左侧握键恢复'
      return '设备已响应制动 · 松键回中'
    }
    return ({received:'电脑已收到制动',pending:'制动处理中 · 等待设备',
      unconfirmed:'制动未确认 · 请现场核查',failed:'制动未确认 · 请现场核查'})[brake.status] ||
      '制动已请求 · 未收到回执'
  }
  let layout = 'single', neutralSince, hint = '', hintUntil = 0
  let phase = '等待电脑选择 VR 控制', retryAt = 0
  function status(text) {
    phase = text
    document.getElementById('vrStatus').dataset.pairing = text
  }
  // A background desktop tab can publish telemetry only once per second.
  // Keep the picture visible independently of the much shorter input deadline.
  const online = () => interruptedAt == null && channel?.readyState === 'open' && !!report && performance.now()-last < 2500
  const fresh = () => online() && performance.now()-last < 300
  const authorized = () => fresh() && canInteract() && report.connected &&
    report.armed === true && report.target === 'dog' && report.layout === layout
  function playVideo() {
    if (video.srcObject && video.paused && (!document.hidden || canInteract())) {
      video.play().catch(()=>{})
    }
  }
  document.addEventListener('visibilitychange',playVideo)
  const wireless = globalThis.location?.origin === 'http://127.0.0.1:8792'
  const pair = async data => {
    if (wireless) return (await import('./link.js')).pairWireless(data)
    const r = await fetch('/pair',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data),signal:AbortSignal.timeout(3000)})
    if (!r.ok) throw Error('pair')
    return r.json()
  }
  function send(sample) {
    if (channel?.readyState !== 'open' || !report) return
    channel.send(JSON.stringify({echo:report.time,layout,...sample}))
  }
  function lock() {
    if (brake) brake.confirm=null
    neutralSince = undefined
    faceAction = 0
    hint = ''
    if (!enabled) return
    enabled = false
    send({active:false})
    onChange()
  }
  function close() {
    enabled = brakeReady = triggerUp = false
    lock()
    if (brake && brake.status!=='acknowledged') brake.status='failed'
    interruptedAt = undefined
    onCloud(null)
    channel = report = stop = null
    clearVideo()
    const old=pc
    pc=null
    old?.close()
    onChange()
  }
  async function poll() {
    if (enabled && (!fresh() || !videoReady())) lock()
    playVideo()
    if (pending || online() || performance.now()<retryAt) return
    // A sleeping headset can lose the USB/Wi-Fi pairing tunnel while the
    // existing WebRTC connection is still recoverable.
    if (pc && performance.now()-(interruptedAt ?? last) < (interruptedAt != null ? 35000 : channel ? 25000 : 10000)) {
      if (enabled) lock()
      return
    }
    if (pc) close()
    pending = true
    try {
      const {id,sdp} = await pair({})
      delete document.getElementById('vrStatus').dataset.pairError
      if (!sdp || (document.hidden && !canInteract())) {
        retryAt = performance.now()+600
        status('等待电脑选择 VR 控制')
        return
      }
      status('已收到连接请求')
      const peer = pc = new RTCPeerConnection({iceServers:[]})
      last = performance.now()
      peer.onconnectionstatechange = () => {
        if (pc !== peer) return
        if (peer.connectionState==='connected') {
          if (interruptedAt != null) {
            interruptedAt=undefined
            last=performance.now()
            status('正在恢复画面')
          } else status('已连接电脑')
        }
        else if (peer.connectionState==='connecting') status('正在建立局域网连接')
        else if (peer.connectionState==='disconnected') {
          interruptedAt ??= performance.now()
          status('连接中断，正在重试')
          lock()
          report=null
          frameTime=-Infinity
          brakeReady=triggerUp=false
          if (brake?.status==='sent') brake.status='failed'
          onChange()
        } else if (peer.connectionState==='failed') {
          status('连接中断，正在重试')
          close()
        }
      }
      peer.ontrack = e => {
        if (peer!==pc || e.track.kind!=='video') return
        lock()
        clearVideo()
        track=e.track
        video.srcObject = new MediaStream([track])
        const invalidate=()=>{
          if (peer!==pc || track!==e.track) return
          frameTime=-Infinity
          lock()
        }
        track.onmute=track.onended=invalidate
        function frame() {
          if (peer!==pc || track!==e.track) return
          if ((enabled || brake) && !videoReady()) lock()
          if (interruptedAt==null && !track.muted && track.readyState==='live') frameTime=performance.now()
          frameRequest=video.requestVideoFrameCallback(frame)
          onChange()
        }
        frameRequest=video.requestVideoFrameCallback(frame)
        e.track.onunmute = playVideo
        playVideo()
      }
      peer.ondatachannel = e => {
        if (peer!==pc) return
        if (e.channel.label===CLOUD) return onCloud(e.channel)
        if (e.channel.label==='as2-stop') {
          stop=e.channel
          stop.onclose=()=>{if(pc===peer)close()}
          return
        }
        if (e.channel.label!=='as2-drive-v2') return
        channel = e.channel
        channel.onclose = () => { if (pc===peer) close() }
        channel.onmessage = event => {
          if (pc!==peer || interruptedAt!=null) return
          if (!fresh()) lock()
          try { report=JSON.parse(event.data) } catch { return close() }
          if (!Number.isFinite(report?.time) || !['single','dual'].includes(report.layout)) return close()
          last = performance.now()
          status('已连接电脑')
          if (report.layout!==layout || !authorized()) {
            brakeReady=triggerUp=false
            lock()
            layout=report.layout
          }
          if (brake && report.brake?.id===brake.id) brake.status=report.brake.status
          if (brake && (report.brake?.id!==brake.id || brake.status!=='acknowledged')) lock()
          if (brake?.status==='sent' && !authorized()) brake.status='failed'
          retryBrake()
          onChange()
        }
      }
      await peer.setRemoteDescription({type:'offer',sdp})
      await peer.setLocalDescription(await peer.createAnswer())
      while (peer.iceGatheringState!=='complete' && pc===peer && performance.now()-last<4000)
        await new Promise(resolve=>setTimeout(resolve,50))
      if (pc===peer) await pair({id,sdp:peer.localDescription.sdp})
    } catch (error) {
      retryAt = performance.now()+1500
      status(error.name==='PairingError' ? error.message : wireless ?
        '无法无线配对，请检查 Wi-Fi 和电脑 8792 服务' : '请检查 USB 转发和电脑 VR 服务')
      document.getElementById('vrStatus').dataset.pairError = error.name
      close()
    }
    finally { pending = false }
  }
  function sample({left,right,leftButtons:l,rightButtons:r,tracked,leftTracked=tracked,rightTracked=tracked}) {
    if (!authorized()) return lock()
    const dual = layout==='dual'
    const stopButton = dual ? r?.[5] : l?.[0]
    // Read the surviving hand even if the other grip no longer has a pose.
    // A trigger already held when entering XR must not engage the brake.
    const backup = dual && !rightTracked && leftTracked && triggerUp && l?.[0]?.pressed
    if (!brake && brakeReady && (stopButton?.pressed || backup)) {
      brake={id:++brakeId,status:'sent'}
      retryBrake()
      lock()
      return
    }
    triggerUp = leftTracked && l?.[0]?.pressed===false
    if (!tracked || !videoReady() || stop?.readyState!=='open') return lock()
    if (!stopButton || !l?.[1] || !l[3] || !l[4] || !l[5] || (dual && !r?.[4])) return lock()
    const axes = [left?.[3],dual ? right?.[2] : left?.[2]]
    if (!axes.every(v=>Number.isFinite(v) && Math.abs(v)<=1)) return lock()
    const grip=l[1].pressed, x=l[4].pressed, y=l[5].pressed
    const now = performance.now()
    const atRest = axes.every(v=>Math.abs(v)<.2)
    if (brake) {
      // The receipt only confirms the stop RPC. Require a fresh, deliberate
      // grip click after release and centering. Never replay the prior jog.
      if (report.brake?.id!==brake.id || brake.status!=='acknowledged' ||
          !leftTracked || !atRest || l[0]?.pressed!==false || l[3].pressed || x || y ||
          (dual && (!rightTracked || r[3]?.pressed!==false || r[4].pressed || stopButton.pressed ||
            !(Math.abs(left[2])<.2 && Math.abs(right[3])<.2)))) return lock()
      if (!brake.confirm) {
        if (grip!==false) return lock()
        neutralSince ??= now
        if (now-neutralSince>=120) brake.confirm='ready'
      } else if (grip===true) {
        brake.confirm='pressed'
      } else if (grip===false && brake.confirm==='pressed') {
        brake=null
        lock()
      }
      return
    }
    if (!enabled) {
      if (stopButton.pressed || x || y || l[3].pressed || (dual && r[4].pressed) || !atRest) {
        neutralSince=undefined
        hint=stopButton.pressed ? (dual?'请松开右手 B 键':'请松开左扳机') : ''
        return
      }
      hint=''
      neutralSince ??= now
      if (now-neutralSince<120) return
      enabled=brakeReady=true
      sent=-Infinity
    }
    if (Number(x)+Number(y)+(dual ? Number(l[3].pressed)+Number(r[4].pressed) : 0)>1) return lock()
    // Latch the modifier on the press. Releasing the grip first must never
    // turn a recovery command into a second, different posture command.
    if (dual) faceAction = r[4].pressed?1:x?4:y?8:l[3].pressed?16:0
    else if (!x && !y) faceAction=0
    else if (!faceAction) faceAction=x ? (grip?16:4) : (grip?8:1)
    const buttons = faceAction
    if (buttons===8 && sample.buttons!==8 && (!atRest || report.canRecover===false)) {
      hint = !atRest ? '请回中后重试' : '当前姿态不可恢复站立'
      hintUntil=now+1600
    }
    const centered = axes.every(v=>Math.abs(v)<.42)
    if (now-sent<40 && buttons===sample.buttons && centered===sample.centered) return
    sent = now
    sample.buttons = buttons
    sample.centered = centered
    send({active:true,videoReady:true,axes,buttons})
  }
  function snapshot() {
    const permitted=authorized(), active=enabled && permitted && videoReady()
    const canBrake=permitted && brakeReady && !brake && stop?.readyState==='open'
    return {enabled:active,brakeReady:canBrake,triggerUp,label:brake?brakeLabel():
      !online()?phase:!canInteract()?'仅监看':!fresh()?'输入暂停 · 等待通信':
      !report.layout?'请刷新电脑驾驶页':!permitted?'仅监看 · 电脑端未就绪':
      !videoReady()?'输入暂停 · 等待新画面':stop?.readyState!=='open'?'等待制动通道':
      !active?hint || (layout==='dual'?'松键并将双杆回中':'松键并将左杆回中'):
      hint && performance.now()<hintUntil?hint:
      report.input || '控制中'}
  }
  return {video,poll,sample,snapshot,lock,
    pause(){ frameTime=-Infinity; lock() },
    endSession(){ lock(); brakeReady=triggerUp=false; brake=null },
    get layout(){return layout},
    get imageAt(){return frameTime},
    get videoReady(){return videoReady()},
    get telemetry(){
      if (!online()) return null
      const age = Number.isFinite(report.age_ms) ? report.age_ms+performance.now()-last : null
      const joints=report.joints
      return {...report,age_ms:age,motion:fresh() && report.armed && enabled && !brake ? report.motion : null,
        legacy:!Object.hasOwn(report,'joints'),joints:joints?{q:joints.q,age:joints.age+(performance.now()-last)}:null}
    }}
}
