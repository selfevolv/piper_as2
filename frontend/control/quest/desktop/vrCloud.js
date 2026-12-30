import {CLOUD,encodeCloud} from '../cloud.js'

function samples(stream) {
  const video=document.createElement('video')
  video.muted=video.playsInline=true
  video.srcObject=stream
  const canvas=document.createElement('canvas')
  canvas.width=320
  canvas.height=180
  const ctx=canvas.getContext('2d',{willReadFrequently:true})
  let id, frames=[]
  function capture(now) {
    if (!video.srcObject) return
    id=video.requestVideoFrameCallback(capture)
    if (now-frames.at(-1)?.time<55 || Math.abs(video.videoWidth/video.videoHeight-16/9)>.02) return
    try {
      ctx.drawImage(video,0,0,320,180)
      frames.push({time:now,rgba:ctx.getImageData(0,0,320,180).data})
      if (frames.length>10) frames.shift()
    } catch { frames=[] }
  }
  id=video.requestVideoFrameCallback?.(capture)
  video.play().catch(()=>{})
  return {
    closest(time) {
      let best=120, match
      for(const f of frames) {
        const dt=Math.abs(time-f.time)
        if (dt<best) {best=dt;match=f.rgba}
      }
      return match
    },
    close() {
      if (id!=null) video.cancelVideoFrameCallback?.(id)
      video.srcObject=null
      frames=[]
    },
  }
}

// One opt-in, lossy channel. No new robot session, recording or control RPC.
// A headset heartbeat describes demand, never an address or an SSH command.
export function attachCloud(pc,stream,congested) {
  const channel=pc.createDataChannel(CLOUD,{ordered:false,maxRetransmits:0})
  let ws, video, current, watchdog, echo=-1, last=-1, wantedAt
  function stop() {
    clearTimeout(watchdog)
    video?.close()
    video=current=null
    if (ws) {
      ws.onopen=ws.onmessage=ws.onclose=null
      ws.close()
      ws=null
    }
  }
  function start(source) {
    current=source
    video=samples(source)
    const url=new URL('/api/vr/cloud',location.href)
    url.protocol=location.protocol==='https:'?'wss:':'ws:'
    ws=new WebSocket(url)
    let requested, stamp=0, offset=Infinity
    function next() {
      requested=performance.now()
      ws.send('next')
    }
    ws.onopen=next
    ws.onclose=()=>{
      stop()
      if (channel.readyState==='open') channel.send('unavailable')
    }
    ws.onmessage=event=>{
      const now=performance.now()
      if (!current || stream()!==current || now-wantedAt>1200 || channel.readyState!=='open') return stop()
      const waited=now-requested
      next()
      if (channel.bufferedAmount || congested() || last===echo) return
      let packet
      try {packet=JSON.parse(event.data)} catch {return}
      const time=Number(packet?.stamp)*1e-9
      if (!packet?.calibrated || !packet.pose || !Number.isFinite(time) || time<=stamp) return
      if (!packet.projected) return
      // The reader starts over SSH on first demand. Ignore its initial delay.
      // Map relative sensor times to desktop presentation times by the lowest
      // observed arrival delay. The two streams have no shared hardware clock.
      if (!stamp && waited>1200) return
      stamp=time
      offset=Math.min(offset,now-time*1000)
      const lag=now-(time*1000+offset)
      if (lag>500 || waited>1300) return
      const rgba=video.closest(now-lag-Math.min(200,Math.max(0,waited-200)/2))
      const buffer=encodeCloud(packet.projected,packet.pose,time,echo,rgba,Math.max(lag,waited/2))
      if (buffer) {
        channel.send(buffer)
        last=echo
      }
    }
  }
  channel.onmessage=({data})=>{
    if (data==='off') return stop()
    if (typeof data!=='string' || data.length>32 || !Number.isFinite(+data) || +data<=echo) return
    echo=+data
    const source=stream()
    if (!source || source!==current) stop()
    if (!source) return
    wantedAt=performance.now()
    clearTimeout(watchdog)
    watchdog=setTimeout(stop,1200)
    if (!ws) start(source)
  }
  channel.onclose=stop
  return ()=>{
    channel.onmessage=channel.onclose=null
    stop()
  }
}
