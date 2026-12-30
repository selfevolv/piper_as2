import {onScopeDispose, reactive, watch} from 'vue'
import {useEventListener} from '@vueuse/core'
import {useRtc} from '../../../communication/webrtc/rtc'
import {driveJoints,previewMotion} from '../cloud.js'
import {attachCloud} from './vrCloud.js'
import {vrInput} from './vrInput.js'

const endpoint = '/api/vr/pair'
const delay = ms => new Promise(resolve=>setTimeout(resolve,ms))

export function useVrDrive(live, controls) {
  const rtc = useRtc()
  const {control,vrActions} = controls
  const state = reactive({connected:false,link:'未连接',input:'输入暂停',
    layout:localStorage.getItem('as2.vrLayout')==='dual'?'dual':'single'})
  // age_ms belongs to a specific dashboard response. Heartbeats cannot refresh it.
  let observedAt = performance.now(), layoutSince = 0
  watch(()=>live.panel.current,()=>{observedAt=performance.now()},{flush:'sync'})
  watch(()=>rtc.connected && state.connected,(active,_,cleanup)=>{
    if (!active) return
    rtc.video(true,'quest')
    cleanup(()=>rtc.video(false,'quest'))
  })
  const {reset,sample} = vrInput({...vrActions,change:text=>{state.input=text}})
  const videoTrack = () => rtc.videoStream?.getVideoTracks()[0] || null
  let peer, sender
  watch(()=>rtc.videoStream,(stream,_,cleanup)=>{
    function update() {
      if (!sender) return
      // Release held input before replacing the camera track.
      reset()
      const current=peer
      sender.replaceTrack(videoTrack()).catch(()=>current?.close())
    }
    update()
    stream?.addEventListener('addtrack',update)
    stream?.addEventListener('removetrack',update)
    cleanup(()=>{
      stream?.removeEventListener('addtrack',update)
      stream?.removeEventListener('removetrack',update)
    })
  })
  watch(()=>state.layout,layout=>{
    layoutSince=performance.now()
    reset()
    localStorage.setItem('as2.vrLayout',layout)
  },{flush:'sync'})
  useEventListener(window,'blur',reset)
  useEventListener(document,'visibilitychange',reset)
  useEventListener(window,'workspace:settings-open',reset)
  // Status polls replace panel.current even when control eligibility is unchanged.
  watch([()=>live.canDrive,()=>control.stopping],reset,{flush:'sync'})
  watch(()=>control.vr,(on,_,cleanup)=>{
    if (!on) return
    const abort = new AbortController()
    const {signal} = abort
    let timer, localPeer, releaseCloud
    function disconnect() {
      clearInterval(timer)
      releaseCloud?.()
      releaseCloud=undefined
      state.connected=false
      reset()
      localPeer?.close()
      if (peer === localPeer) peer = sender = null
    }
    cleanup(()=>{abort.abort();disconnect();state.link='未连接'})
    async function pair(data) {
      const response=await fetch(endpoint,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data),credentials:'omit',
        signal:AbortSignal.any([signal,AbortSignal.timeout(3000)])})
      if (!response.ok) throw Error(response.status===503?'disabled':'pair')
      return response.json()
    }
    async function connect() {
      while (!signal.aborted) {
        try {
          state.link='等待 Quest 3'
          const pc = localPeer = peer = new RTCPeerConnection({iceServers:[]})
          const channel = pc.createDataChannel('as2-drive-v2',{ordered:true,maxRetransmits:0})
          // Unreliable motion samples must never block reliable stop delivery.
          const stop = pc.createDataChannel('as2-stop',{ordered:true})
          releaseCloud=attachCloud(pc,()=>peer===pc && rtc.connected && state.connected &&
            !document.hidden && live.panel.current?.connected && videoTrack()?.readyState==='live'
            ? rtc.videoStream : null,()=>channel.bufferedAmount>0 || stop.bufferedAmount>0)
          sender=pc.addTransceiver('video',{direction:'sendonly'}).sender
          await sender.replaceTrack(videoTrack())
          const id=crypto.randomUUID()
          const start=performance.now()
          await pc.setLocalDescription(await pc.createOffer())
          while (!signal.aborted && pc.iceGatheringState!=='complete' && performance.now()-start<4000) await delay(50)
          await pair({id,sdp:pc.localDescription.sdp})
          while (!signal.aborted && performance.now()-start<28000) {
            await delay(450)
            const answer=await pair({})
            if (answer.id===id) {
              state.link='正在连接 Quest 3'
              await pc.setRemoteDescription({type:'answer',sdp:answer.sdp})
              break
            }
          }
          if (signal.aborted) return
          if (!pc.remoteDescription) throw Error('no answer')
          channel.onclose=()=>{ if(peer===pc)reset() }
          stop.onclose=channel.onclose
          let lastEcho=-1, brake=null, stoppedAt=-1, interruptedAt
          // A transient ICE interruption must release input immediately.
          // Keep the peer briefly so waking does not require another ADB tunnel.
          pc.onconnectionstatechange=()=>{
            if (pc!==peer) return
            if (pc.connectionState==='disconnected') {
              interruptedAt ??= performance.now()
              state.connected=false
              state.link='等待 Quest 3 恢复'
              reset()
            } else if (pc.connectionState==='connected' && interruptedAt!=null) {
              interruptedAt=undefined
              lastEcho=performance.now()
              reset()
            } else if (['closed','failed'].includes(pc.connectionState)) reset()
          }
          stop.onmessage=async e=>{
            if (pc!==peer || typeof e.data!=='string' || e.data.length>300) return
            let packet
            try { packet=JSON.parse(e.data) } catch { return }
            const now=performance.now()
            if (!Number.isSafeInteger(packet?.id) || packet.id<1 || packet.id<=(brake?.id??0) ||
                !Number.isFinite(packet.echo) || packet.echo<layoutSince || packet.echo>now ||
                now-packet.echo>300 || packet.layout!==state.layout) return
            const receipt=brake={id:packet.id,status:'received'}
            stoppedAt=now
            reset()
            try {
              receipt.status=await vrActions.brake() || 'failed'
            } catch { receipt.status='failed' }
          }
          channel.onmessage=e=>{
            if (pc!==peer || typeof e.data!=='string' || e.data.length>300) return
            try {
              const packet=JSON.parse(e.data)
              const age=performance.now()-packet.echo
              if (interruptedAt!=null || !Number.isFinite(packet.echo) || packet.echo<lastEcho || age<0 || age>300) return reset()
              if (stop.readyState!=='open' || packet.echo<=stoppedAt || packet.layout!==state.layout || packet.echo<layoutSince) {
                reset()
                if (!packet.layout) state.input='请刷新头显页面'
                return
              }
              lastEcho=packet.echo
              sample(packet)
            } catch { reset() }
          }
          timer=setInterval(()=>{
            if (interruptedAt!=null || channel.readyState!=='open' || channel.bufferedAmount>4096) return
            const {connected,state:pose,age_ms,lowstate}=live.panel.current
            const time=performance.now()
            if (brake?.status==='pending' && !live.stopping) brake.status='unconfirmed'
            channel.send(JSON.stringify({time,target:'dog',layout:state.layout,brake,
              connected,age_ms:Number.isFinite(age_ms)?age_ms+time-observedAt:null,
              ...(connected ? driveJoints(lowstate,time-observedAt,rtc.jointFrame(),time) : {joints:null}),
              mode:pose?.fsm_id,rpy_deg:pose?.rpy_deg,armed:vrActions.ready() && stop.readyState==='open',
              motion:previewMotion(control.input),
              canRecover:vrActions.canRecover(),input:state.input}))
          },60)
          while (!signal.aborted && !['failed','closed'].includes(pc.connectionState) &&
              (interruptedAt==null || performance.now()-interruptedAt<35000) &&
              stop.readyState!=='closed' && channel.readyState!=='closed' && (channel.readyState==='open'||performance.now()-start<30000)) {
            if (interruptedAt==null && channel.readyState==='open' && stop.readyState==='open') {
              state.connected=true
              state.link='Quest 3 已连接'
            }
            await delay(150)
          }
        } catch (error) {
          if (!signal.aborted) state.link=error.message==='disabled'?'请用 -VR 启动工作台':
            error.message==='no answer'?'等待 Quest 3':'检查头显连接与 VR 服务'
        } finally { if (!signal.aborted) disconnect() }
        await delay(1200)
      }
    }
    void connect()
  },{flush:'sync'})
  onScopeDispose(()=>{control.vr=false;reset()})
  return {state}
}
