// One upstream video subscription per authenticated workbench session.
// The channel carries local SDP only. Media stays on native video-only peers.
export function tabVideo(group, source, upstream, display) {
  if (!group || !navigator.locks || !globalThis.BroadcastChannel) {
    display(source)
    return {watch:upstream, close(){}}
  }
  const name = 'as2.video.' + group
  const channel = new BroadcastChannel(name)
  const id = crypto.randomUUID()
  const abort = new AbortController()
  const peers = new Map()
  let leader = false, watching = false, sending = false, release
  const send = (type, to, fields) => {
    if (!abort.signal.aborted) channel.postMessage({type, from:id, to, ...fields})
  }

  function update() {
    const needed = leader && (watching || peers.size > 0)
    if (needed === sending) return
    sending = needed
    upstream(needed)
  }
  function drop(key, replacing = false) {
    const peer = peers.get(key)
    peers.delete(key)
    peer?.finish?.()
    peer?.pc.close()
    if (!replacing) update()
  }
  function clear() {
    for (const key of peers.keys()) drop(key)
    display(null)
  }
  function request() {
    if (!leader && watching) send('watch')
  }

  // With no STUN/TURN, gather host candidates before sending each description.
  async function connect(key, token, offer) {
    const pc = new RTCPeerConnection({iceServers:[]})
    const valid = () => peers.get(key)?.pc === pc
    const peer = {pc,token}
    peers.set(key, peer)
    const failed = () => {
      if (!valid()) return
      drop(key)
      if (!leader) {
        display(null)
        request()
      } else send('retry',key,{token})
    }
    pc.onconnectionstatechange = () => {
      if (pc.connectionState === 'failed') failed()
    }
    try {
      if (offer) {
        pc.ontrack = ({track}) => {
          if (valid() && track.kind === 'video') display(new MediaStream([track]))
        }
        await pc.setRemoteDescription(offer)
      } else {
        pc.addTransceiver(source.getVideoTracks()[0], {direction:'sendonly'})
        update()
      }
      await pc.setLocalDescription()
      if (!valid()) return
      if (pc.iceGatheringState !== 'complete') await new Promise(done => {
        peer.finish = done
        pc.onicegatheringstatechange = () => {
          if (pc.iceGatheringState === 'complete') done()
        }
      })
      if (valid()) send(offer?'answer':'offer', key, {token,sdp:pc.localDescription.toJSON()})
    } catch { failed() }
  }

  channel.onmessage = ({data:{type,from,to,token,sdp}}) => {
    if (to && to !== id) return
    const peer = peers.get(from)
    if (leader) {
      if (type === 'leave') drop(from)
      if (type === 'watch') {
        if (peer) drop(from, true)
        connect(from,crypto.randomUUID())
      }
      if (type === 'answer' && peer && peer.token === token) {
        peer.pc.setRemoteDescription(sdp).catch(()=>{
          if (peers.get(from) === peer) {
            drop(from)
            send('retry',from,{token})
          }
        })
      }
    } else if (watching) {
      if (type === 'leader' || (type === 'retry' && peer?.token === token)) {
        clear()
        request()
      }
      if (type === 'offer') {
        clear()
        connect(from,token,sdp)
      }
    }
  }

  navigator.locks.request(name, {signal:abort.signal}, () => new Promise(done => {
    if (abort.signal.aborted) return done()
    release = done
    clear()
    leader = true
    display(source)
    update()
    send('leader')
  })).catch(error => {
    if (!abort.signal.aborted) console.error(error)
  })

  return {
    watch(enabled) {
      if (watching === enabled) return
      watching = enabled
      if (leader) update()
      else if (enabled) request()
      else {
        send('leave')
        clear()
      }
    },
    close() {
      if (!leader) send('leave')
      abort.abort()
      channel.close()
      leader = false
      clear()
      release?.()
    }
  }
}
